import { useCallback, useEffect, useRef, useState } from 'react'
import { Languages, RefreshCw, X } from 'lucide-react'
import { Button, IconButton } from '../../ui'
import { Prose } from '../../ui/Prose'
import { tr, trf } from '../../i18n'
import { materialAssetUrl } from '../../services/materialApi'
import {
  fetchMaterialTranslation,
  streamMaterialTranslation,
  type MaterialTranslationEvent,
} from '../../services/materialTranslationApi'
import s from './materials.module.css'

type Status = 'loading' | 'streaming' | 'ready' | 'error'

/** Collapsible Chinese translation for English-dominant materials. */
export function MaterialTranslationPanel({
  materialId,
  onClose,
}: {
  materialId: number
  onClose: () => void
}) {
  const [status, setStatus] = useState<Status>('loading')
  const [content, setContent] = useState('')
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null)
  const [stale, setStale] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  const start = useCallback(async () => {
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
          void start()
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
  }, [materialId, start])

  const streaming = status === 'streaming'
  return (
    <section
      className={s.translationPanel}
      data-testid="material-translation-panel"
      aria-label={tr('中文翻译')}
    >
      <div className={s.translationHead}>
        <div className={s.translationTitle}>
          <Languages size={15} aria-hidden />
          <span>
            {streaming && progress && progress.total > 0
              ? trf('中文翻译 · 第 {0}/{1} 段', [progress.done, progress.total])
              : tr('中文翻译')}
          </span>
        </div>
        <div className={s.translationActions}>
          <Button
            size="sm"
            variant="secondary"
            icon={<RefreshCw />}
            loading={streaming}
            data-testid="retranslate-material"
            onClick={() => void start()}
          >
            {tr('重新翻译')}
          </Button>
          <IconButton label={tr('关闭翻译')} data-testid="close-translation" onClick={onClose}>
            <X />
          </IconButton>
        </div>
      </div>

      {status === 'loading' && <p className={s.translationHint}>{tr('正在读取已缓存的翻译…')}</p>}
      {streaming && !content && (
        <p className={s.translationHint}>
          {tr('正在翻译全文，请稍候；关闭面板可取消本次翻译。')}
        </p>
      )}
      {stale && !streaming && (
        <p className={s.translationHint}>
          {tr('原文已更新，当前译文可能过期，可点击「重新翻译」。')}
        </p>
      )}
      {error && (
        <div className={s.translationError} role="alert">
          <span>{error}</span>
          {status === 'error' && (
            <Button size="sm" variant="secondary" onClick={() => void start()}>
              {tr('重试')}
            </Button>
          )}
        </div>
      )}
      {content && (
        <div className={s.translationBody} data-testid="material-translation-content">
          <Prose resolveImageSrc={src => materialAssetUrl(materialId, src)}>{content}</Prose>
        </div>
      )}
      {streaming && content && <p className={s.translationHint}>{tr('正在继续翻译…')}</p>}
    </section>
  )
}
