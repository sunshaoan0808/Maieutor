import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Languages, MessageCircle, RefreshCw, X } from 'lucide-react'
import { Button, IconButton } from '../../ui'
import { Prose } from '../../ui/Prose'
import { tr, trf } from '../../i18n'
import { materialAssetUrl } from '../../services/materialApi'
import {
  fetchMaterialTranslation,
  streamMaterialTranslation,
  type MaterialTranslationEvent,
} from '../../services/materialTranslationApi'
import { buildBilingualPages } from './bilingualPages'
import type { BilingualPage } from './bilingualPages'
import s from './materials.module.css'

type Status = 'loading' | 'streaming' | 'ready' | 'error'
type TranslationView = 'bilingual' | 'chinese'

export { buildBilingualPages }
export type { BilingualPage }

/** Collapsible Chinese translation for English-dominant materials. */
export function MaterialTranslationPanel({
  materialId,
  source,
  pageRange,
  onClose,
  onAskParagraph,
  canAskParagraph,
}: {
  materialId: number
  source?: string
  pageRange?: [number, number] | null
  onClose: () => void
  onAskParagraph?: (text: string) => void
  canAskParagraph?: (text: string) => boolean
}) {
  const [view, setView] = useState<TranslationView>('bilingual')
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
  const bilingualPages = useMemo(
    () => (source ? buildBilingualPages(source, content, pageRange) : []),
    [source, content, pageRange],
  )
  const bilingualAvailable = bilingualPages.some(page => page.source.length > 0)
  const bilingual = view === 'bilingual' && bilingualAvailable
  return (
    <section
      className={`${s.translationPanel}${bilingual ? ` ${s.translationPanelBilingual}` : ''}`}
      data-testid="material-translation-panel"
      aria-label={bilingual ? tr('中英对照') : tr('中文翻译')}
      data-view={bilingual ? 'bilingual' : 'chinese'}
    >
      <div className={s.translationHead}>
        <div className={s.translationTitle}>
          <Languages size={15} aria-hidden />
          <span>
            {streaming && progress && progress.total > 0
              ? trf('中英对照 · 第 {0}/{1} 段', [progress.done, progress.total])
              : bilingual
                ? tr('中英对照')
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
      {content && bilingualAvailable && (
        <div className={s.translationViews} role="group" aria-label={tr('翻译显示方式')}>
          <button
            type="button"
            className={`${s.translationViewBtn}${view === 'bilingual' ? ` ${s.translationViewActive}` : ''}`}
            aria-pressed={view === 'bilingual'}
            onClick={() => setView('bilingual')}
          >
            {tr('中英对照')}
          </button>
          <button
            type="button"
            className={`${s.translationViewBtn}${view === 'chinese' ? ` ${s.translationViewActive}` : ''}`}
            aria-pressed={view === 'chinese'}
            onClick={() => setView('chinese')}
          >
            {tr('中文译文')}
          </button>
        </div>
      )}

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
        <div
          className={`${s.translationBody}${bilingual ? ` ${s.bilingualBody}` : ''}`}
          data-testid="material-translation-content"
        >
          {bilingual ? (
            bilingualPages.map(page => (
              <article
                key={page.page}
                className={s.bilingualPage}
                data-testid="bilingual-page"
              >
                <div className={s.bilingualPageHead}>
                  {page.endPage && page.endPage !== page.page
                    ? trf('第 {0}–{1} 页', [page.page, page.endPage])
                    : trf('第 {0} 页', [page.page])}
                </div>
                {page.translation.length === 0 ? (
                  <>
                    {page.source.map((text, index) => (
                      <p key={index} className={s.bilingualEn} lang="en">{text}</p>
                    ))}
                    <p className={s.bilingualMissing}>{tr('本页暂无中文译文')}</p>
                  </>
                ) : (
                  <div className={s.bilingualPairs}>
                    {page.pairs.map((pair, index) => {
                      const showAsk = Boolean(onAskParagraph) && (canAskParagraph ? canAskParagraph(pair.source) : true)
                      return (
                        <div key={index} className={s.bilingualPair} data-testid="bilingual-pair">
                          <p className={s.bilingualEn} lang="en">{pair.source}</p>
                          {showAsk && (
                            <button
                              type="button"
                              className={s.bilingualAsk}
                              aria-label={tr('就这一段问教练')}
                              onClick={() => onAskParagraph?.(pair.source)}
                            >
                              <MessageCircle size={12} aria-hidden />
                              <span>{tr('问教练')}</span>
                            </button>
                          )}
                          {pair.translation ? (
                            <p className={s.bilingualZh} lang="zh-CN">{pair.translation}</p>
                          ) : (
                            <p className={s.bilingualMissing}>{tr('本段暂无中文译文')}</p>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}
              </article>
            ))
          ) : (
            <Prose resolveImageSrc={src => materialAssetUrl(materialId, src)}>{content}</Prose>
          )}
        </div>
      )}
      {streaming && content && <p className={s.translationHint}>{tr('正在继续翻译…')}</p>}
    </section>
  )
}
