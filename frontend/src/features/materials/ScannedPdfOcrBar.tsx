import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, Loader2, ScanText, Settings2, Square } from 'lucide-react'
import { qk, queryClient } from '../../app/queryClient'
import { useShell } from '../../app/shell/shellStore'
import { tr, trf } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  cancelMaterialOcrJob,
  getMaterialOcrStatus,
  startMaterialOcr,
  type MaterialChapter,
  type MaterialItem,
  type MaterialOcrStatus,
} from '../../services/materialApi'
import { Button, Select, toast } from '../../ui'
import { kindOf } from './materialModel'
import s from './materials.module.css'

export interface ScannedPdfOcrBarProps {
  material: MaterialItem
  chapters?: MaterialChapter[]
  currentPage?: number
  compact?: boolean
  onOcrCompleted?: () => void
}

const POLL_INTERVAL_MS = 2500
const MAX_CHAPTER_OCR_PAGES = 50
const PLACEHOLDER_CHUNK_RE = /^(?:第\s*\d+\s*部分（第\s*\d+[–-]\d+\s*页）|全文（第\s*1[–-]\d+\s*页）)$/
const NON_CONFIG_OCR_ERROR_RE = /最多支持\s*\d+\s*页|页码范围|分段识别|无效的页码|已取消|正在进行中|章节不存在|缺少页码范围/

function isPlaceholderChunkTitle(title: string): boolean {
  return PLACEHOLDER_CHUNK_RE.test(title.trim())
}

// OCR jobs can include several lines such as “P.3: RuntimeError: …”.
function ocrErrorMessage(message: string) {
  return message.replace(/^((?:P\.\d+: )?(?:\w+Error: )?)(.+)$/gm, (_line, prefix, detail) => prefix + tr(detail))
}

export function ScannedPdfOcrBar({
  material,
  chapters = [],
  currentPage,
  compact = false,
  onOcrCompleted,
}: ScannedPdfOcrBarProps) {
  const isPdf = kindOf(material) === 'pdf'
  const [ocrStatus, setOcrStatus] = useState<MaterialOcrStatus | null>(null)
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [manualChapterId, setManualChapterId] = useState<number | null>(null)
  const [rangeStart, setRangeStart] = useState<number>(1)
  const [rangeEnd, setRangeEnd] = useState<number>(MAX_CHAPTER_OCR_PAGES)

  const wasRunningRef = useRef(false)
  const onOcrCompletedRef = useRef(onOcrCompleted)
  onOcrCompletedRef.current = onOcrCompleted

  const invalidateAfterOcr = useCallback((materialId: number) => {
    void queryClient.invalidateQueries({ queryKey: qk.materials })
    void queryClient.invalidateQueries({ queryKey: ['materials', 'detail', materialId] })
    void queryClient.invalidateQueries({ queryKey: ['materials', materialId, 'chapters'] })
    void queryClient.invalidateQueries({ queryKey: ['material-first-lesson'] })
    void queryClient.invalidateQueries({ queryKey: ['material', 'workspace', materialId] })
    onOcrCompletedRef.current?.()
  }, [])

  // Reset state and passively load OCR status when material changes
  useEffect(() => {
    setOcrStatus(null)
    setErrorMsg(null)
    setBusyAction(null)
    setManualChapterId(null)
    wasRunningRef.current = false

    if (!isPdf || typeof getMaterialOcrStatus !== 'function') return
    let cancelled = false
    void getMaterialOcrStatus(material.id)
      .then(status => {
        if (cancelled) return
        setOcrStatus(status)
        if (status?.active_job?.status === 'running') {
          wasRunningRef.current = true
        }
      })
      .catch(() => {
        // Passive load: silently ignore transient or unavailable endpoint errors
      })
    return () => {
      cancelled = true
    }
  }, [material.id, isPdf])

  const activeJob = ocrStatus?.active_job?.status === 'running' ? ocrStatus.active_job : null
  const isRunning = Boolean(activeJob)

  // Poll every 2.5s while a job is running; stop and invalidate when finished
  useEffect(() => {
    if (!isPdf || !isRunning || typeof getMaterialOcrStatus !== 'function') return
    let cancelled = false
    const timer = window.setInterval(() => {
      void getMaterialOcrStatus(material.id)
        .then(status => {
          if (cancelled || !status) return
          setOcrStatus(status)
          const stillRunning = status.active_job?.status === 'running'
          if (wasRunningRef.current && !stillRunning) {
            wasRunningRef.current = false
            invalidateAfterOcr(material.id)
          }
        })
        .catch(() => {
          // Keep polling quietly on transient network hiccup
        })
    }, POLL_INTERVAL_MS)

    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [material.id, isPdf, isRunning, invalidateAfterOcr])

  // Top-level or page-bearing chapters for thick-doc chapter OCR
  const selectableChapters = useMemo(() => {
    if (!chapters.length) return []
    const withPages = chapters.filter(c => c.page_start != null || c.page_end != null)
    return withPages.length > 0 ? withPages : chapters
  }, [chapters])

  const selectedChapter = useMemo(() => {
    if (!selectableChapters.length) return null
    if (manualChapterId != null) {
      const found = selectableChapters.find(c => c.id === manualChapterId)
      if (found) return found
    }
    if (currentPage != null && currentPage >= 1) {
      const covering = selectableChapters.find(
        c =>
          c.page_start != null &&
          c.page_end != null &&
          currentPage >= c.page_start &&
          currentPage <= c.page_end,
      )
      if (covering) return covering
    }
    return selectableChapters[0]
  }, [selectableChapters, manualChapterId, currentPage])

  const hasPlaceholderOnly = useMemo(
    () => selectableChapters.length > 0 && selectableChapters.every(c => isPlaceholderChunkTitle(c.title)),
    [selectableChapters],
  )

  const chapterSelectOptions = useMemo(
    () =>
      selectableChapters.map(ch => ({
        value: String(ch.id),
        label:
          ch.page_start != null && ch.page_end != null
            ? `${ch.title} (P.${ch.page_start}–${ch.page_end})`
            : ch.title,
      })),
    [selectableChapters],
  )

  const selectedChapterSpan =
    selectedChapter?.page_start != null && selectedChapter.page_end != null
      ? Math.max(1, selectedChapter.page_end - selectedChapter.page_start + 1)
      : 0
  const selectedChapterNeedsRange = !hasPlaceholderOnly && selectedChapterSpan > MAX_CHAPTER_OCR_PAGES

  useEffect(() => {
    if (!isPdf || !selectedChapterNeedsRange || !selectedChapter?.page_start || !selectedChapter.page_end) return
    const sPage = selectedChapter.page_start
    const ePage = Math.min(selectedChapter.page_end, sPage + MAX_CHAPTER_OCR_PAGES - 1)
    setRangeStart(sPage)
    setRangeEnd(ePage)
  }, [isPdf, selectedChapter?.id, selectedChapter?.page_start, selectedChapter?.page_end, selectedChapterNeedsRange])

  const isVisible =
    isPdf && (
      material.outline_status === 'scanned' ||
      Boolean(ocrStatus?.is_scanned) ||
      isRunning
    )

  if (!isVisible) return null

  const pageCount = ocrStatus?.page_count ?? material.page_count ?? 0
  const recognizedPages = ocrStatus?.recognized_pages ?? 0
  const thinThreshold = ocrStatus?.thin_doc_threshold ?? 15
  const isThin = pageCount > 0 && pageCount <= thinThreshold
  const currentPageCached = currentPage != null && ocrStatus?.recognized_page_numbers.includes(currentPage)

  const startJob = async (
    actionKey: string,
    body: {
      scope: 'full' | 'chapter' | 'toc' | 'pages'
      chapter_id?: number
      start_page?: number
      end_page?: number
      force_refresh?: boolean
    },
  ) => {
    if (busyAction || typeof startMaterialOcr !== 'function') return
    setBusyAction(actionKey)
    setErrorMsg(null)
    try {
      const res = await startMaterialOcr(material.id, body)
      if (res.status) {
        setOcrStatus(res.status)
      }
      if (res.job?.status === 'running' || res.status?.active_job?.status === 'running') {
        wasRunningRef.current = true
      } else {
        wasRunningRef.current = false
        invalidateAfterOcr(material.id)
      }
    } catch (err) {
      const msg = getApiErrorMessage(err, tr('启动视觉识别失败，请检查模型配置后重试'))
      setErrorMsg(msg)
      toast.error(msg)
    } finally {
      setBusyAction(null)
    }
  }

  const handleCancel = async () => {
    if (!activeJob || busyAction || typeof cancelMaterialOcrJob !== 'function') return
    setBusyAction('cancel')
    try {
      const res = await cancelMaterialOcrJob(material.id, activeJob.id)
      wasRunningRef.current = false
      setOcrStatus(prev =>
        prev
          ? {
              ...prev,
              active_job: null,
              latest_job: res.job ?? prev.latest_job,
            }
          : prev,
      )
      invalidateAfterOcr(material.id)
      toast.info(tr('已停止识别，已识别页会自动保留'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('停止识别失败，请稍后重试')))
    } finally {
      setBusyAction(null)
    }
  }

  const openAiSettings = () => {
    useShell.getState().openSettings('ai')
  }

  const progressPct =
    activeJob && activeJob.total_pages > 0
      ? Math.min(100, Math.round((activeJob.completed_pages / activeJob.total_pages) * 100))
      : 0

  const latest = ocrStatus?.latest_job
  const incomplete = !isRunning && !errorMsg && latest &&
    (latest.status === 'failed' || latest.status === 'partial' ||
      (latest.status === 'completed' && latest.failed_pages > 0)) ? latest : null
  const latestFailedMsg = incomplete && [
    incomplete.completed_pages > 0 && tr('部分完成'),
    trf('已识别 {0} / {1} 页', [incomplete.completed_pages, incomplete.total_pages]),
    incomplete.error_message ? ocrErrorMessage(incomplete.error_message) : tr('上次视觉识别未完成，请检查模型配置后重试'),
  ].filter(Boolean).join(' · ')

  const chapterButtonLabel = (() => {
    if (!selectedChapter) return ''
    if (selectedChapter.page_start != null && selectedChapter.page_end != null) {
      const span = Math.max(1, selectedChapter.page_end - selectedChapter.page_start + 1)
      return trf('识别本章（第 {0}–{1} 页 · 共 {2} 页）', [
        selectedChapter.page_start,
        selectedChapter.page_end,
        span,
      ])
    }
    return trf('识别本章（{0}）', [selectedChapter.title])
  })()

  return (
    <div
      className={s.ocrBar}
      data-compact={compact || undefined}
      data-running={isRunning || undefined}
      role="region"
      aria-label={tr('扫描版 PDF 视觉识别')}
    >
      <div className={s.ocrTop}>
        <div className={s.ocrSummary}>
          <ScanText size={14} className={s.ocrIcon} aria-hidden />
          <span className={s.ocrSummaryText}>
            {trf('扫描版 PDF · 共 {0} 页 · 已缓存 {1} 页', [pageCount, recognizedPages])}
          </span>
        </div>

        {isRunning && activeJob ? (
          <div className={s.ocrActions}>
            <span className={s.ocrKeepHint}>{tr('已识别页会自动保留')}</span>
            <Button
              size="sm"
              variant="secondary"
              disabled={busyAction !== null}
              loading={busyAction === 'cancel'}
              icon={<Square size={12} />}
              onClick={() => void handleCancel()}
            >
              {tr('停止识别')}
            </Button>
          </div>
        ) : (
          <div className={s.ocrActions}>
            {isThin ? (
              <Button
                size="sm"
                variant="primary"
                disabled={busyAction !== null}
                loading={busyAction === 'full'}
                onClick={() => void startJob('full', { scope: 'full' })}
              >
                {trf('全文转为可搜索文本（{0} 页）', [pageCount])}
              </Button>
            ) : selectableChapters.length === 0 || hasPlaceholderOnly ? (
              <Button
                size="sm"
                variant={currentPage != null && currentPage >= 1 && hasPlaceholderOnly ? 'secondary' : 'primary'}
                disabled={busyAction !== null}
                loading={busyAction === 'toc'}
                onClick={() => void startJob('toc', { scope: 'toc' })}
              >
                {tr('先识别目录页（前 8 页）')}
              </Button>
            ) : (
              <>
                {!compact && selectableChapters.length > 1 && selectedChapter && (
                  <div className={s.ocrChapterSelectWrap}>
                    <Select
                      ariaLabel={tr('选择要识别的章节')}
                      size="sm"
                      value={String(selectedChapter.id)}
                      disabled={busyAction !== null}
                      onValueChange={val => setManualChapterId(Number(val))}
                      options={chapterSelectOptions}
                    />
                  </div>
                )}
                {selectedChapter && selectedChapterNeedsRange ? (
                  <div className={s.ocrRangeGroup} aria-label={tr('分段页码范围')}>
                    <input
                      type="number"
                      className={s.ocrPageInput}
                      aria-label={tr('起始页')}
                      min={1}
                      max={Math.max(1, pageCount)}
                      value={rangeStart}
                      disabled={busyAction !== null}
                      onChange={e => {
                        const next = Math.max(1, Math.min(pageCount || 9999, Number(e.target.value) || 1))
                        setRangeStart(next)
                        if (rangeEnd < next || rangeEnd - next + 1 > MAX_CHAPTER_OCR_PAGES) {
                          setRangeEnd(Math.min(pageCount || next + MAX_CHAPTER_OCR_PAGES - 1, next + MAX_CHAPTER_OCR_PAGES - 1))
                        }
                      }}
                    />
                    <span className={s.ocrRangeSep} aria-hidden>–</span>
                    <input
                      type="number"
                      className={s.ocrPageInput}
                      aria-label={tr('结束页')}
                      min={rangeStart}
                      max={Math.min(Math.max(1, pageCount), rangeStart + MAX_CHAPTER_OCR_PAGES - 1)}
                      value={rangeEnd}
                      disabled={busyAction !== null}
                      onChange={e => {
                        const upper = Math.min(pageCount || 9999, rangeStart + MAX_CHAPTER_OCR_PAGES - 1)
                        const next = Math.max(rangeStart, Math.min(upper, Number(e.target.value) || rangeStart))
                        setRangeEnd(next)
                      }}
                    />
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={busyAction !== null || rangeEnd < rangeStart || rangeEnd - rangeStart + 1 > MAX_CHAPTER_OCR_PAGES}
                      loading={busyAction === 'range'}
                      onClick={() =>
                        void startJob('range', {
                          scope: 'pages',
                          start_page: rangeStart,
                          end_page: rangeEnd,
                        })
                      }
                    >
                      {trf('识别第 {0}–{1} 页（共 {2} 页）', [rangeStart, rangeEnd, Math.max(1, rangeEnd - rangeStart + 1)])}
                    </Button>
                  </div>
                ) : selectedChapter ? (
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={busyAction !== null}
                    loading={busyAction === 'chapter'}
                    onClick={() =>
                      void startJob('chapter', {
                        scope: 'chapter',
                        chapter_id: selectedChapter.id,
                      })
                    }
                  >
                    {chapterButtonLabel}
                  </Button>
                ) : null}
              </>
            )}

            {currentPage != null && currentPage >= 1 && (
              <Button
                size="sm"
                variant={hasPlaceholderOnly ? 'primary' : 'secondary'}
                disabled={busyAction !== null}
                loading={busyAction === 'page'}
                onClick={() =>
                  void startJob('page', {
                    scope: 'pages',
                    start_page: currentPage,
                    end_page: currentPage,
                    ...(currentPageCached ? { force_refresh: true } : {}),
                  })
                }
              >
                {currentPageCached ? `${tr('重新抽取')} · ${tr('仅识别当前页')}` : tr('仅识别当前页')}
              </Button>
            )}
          </div>
        )}
      </div>

      {isRunning && activeJob && (
        <div className={s.ocrProgressWrap}>
          <div
            className={s.ocrProgressTrack}
            role="progressbar"
            aria-label={tr('OCR 识别进度')}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={progressPct}
          >
            <div className={s.ocrProgressFill} style={{ width: `${Math.max(4, progressPct)}%` }} />
          </div>
          <span className={s.ocrProgressText}>
            <Loader2 size={12} className={s.ocrSpin} aria-hidden />
            {trf('已识别 {0} / {1} 页', [activeJob.completed_pages, activeJob.total_pages])}
          </span>
        </div>
      )}

      {(errorMsg || latestFailedMsg) && (
        <div className={s.ocrErrorRow} role="alert">
          <AlertCircle size={13} aria-hidden />
          <span className={s.ocrErrorText}>{errorMsg || latestFailedMsg}</span>
          {!NON_CONFIG_OCR_ERROR_RE.test(errorMsg || latestFailedMsg || '') && (
            <button type="button" className={s.ocrConfigLink} onClick={openAiSettings}>
              <Settings2 size={12} aria-hidden />
              <span>{tr('去配置视觉 OCR 模型')}</span>
            </button>
          )}
        </div>
      )}
    </div>
  )
}
