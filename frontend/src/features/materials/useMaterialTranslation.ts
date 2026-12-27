import { useCallback, useEffect, useRef, useState } from 'react'
import { tr } from '../../i18n'
import {
  fetchMaterialTranslation,
  streamMaterialTranslation,
  type MaterialTranslationEvent,
} from '../../services/materialTranslationApi'

export type MaterialTranslationStatus = 'idle' | 'loading' | 'streaming' | 'ready' | 'error'

/** Loads the cached translation for a material, or streams a fresh one when missing. */
export function useMaterialTranslation(materialId: number | null, enabled: boolean) {
  const [status, setStatus] = useState<MaterialTranslationStatus>('idle')
  const [content, setContent] = useState('')
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null)
  const [stale, setStale] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  const retranslate = useCallback(async () => {
    if (materialId == null) return
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setStatus('streaming')
    setError(null)
    setProgress(null)
    setContent('')
    setStale(false)
    let failed = false
    const handleEvent = (event: MaterialTranslationEvent) => {
      if (controller.signal.aborted) return
      if (event.type === 'progress') {
        setProgress({ done: event.done ?? 0, total: event.total ?? 0 })
      } else if (event.type === 'chunk' && event.content) {
        setContent(prev => (prev ? `${prev}\n\n${event.content}` : event.content ?? ''))
      } else if (event.type === 'final' && event.content) {
        setContent(event.content)
      } else if (event.type === 'error') {
        failed = true
        setError(event.message ?? tr('翻译失败，请稍后重试'))
        setStatus('error')
      }
    }
    try {
      await streamMaterialTranslation({ materialId, signal: controller.signal, onEvent: handleEvent })
      if (!controller.signal.aborted && !failed) setStatus('ready')
    } catch (thrown) {
      if (controller.signal.aborted) return
      setError(thrown instanceof Error ? thrown.message : tr('翻译失败，请稍后重试'))
      setStatus('error')
    }
  }, [materialId])

  useEffect(() => {
    if (!enabled || materialId == null) {
      abortRef.current?.abort()
      setStatus('idle')
      return
    }
    let cancelled = false
    abortRef.current?.abort()
    setStatus('loading')
    setError(null)
    setProgress(null)
    setStale(false)
    fetchMaterialTranslation(materialId)
      .then(cache => {
        if (cancelled) return
        if (cache.content) {
          setContent(cache.content)
          setStale(cache.stale)
          setStatus('ready')
        } else {
          setContent('')
          void retranslate()
        }
      })
      .catch(thrown => {
        if (cancelled) return
        setError(thrown instanceof Error ? thrown.message : tr('读取翻译缓存失败，请稍后重试'))
        setStatus('error')
      })
    return () => {
      cancelled = true
      abortRef.current?.abort()
    }
  }, [enabled, materialId, retranslate])

  return { status, content, progress, stale, error, retranslate }
}
