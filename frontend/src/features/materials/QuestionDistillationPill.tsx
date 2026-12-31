import { useContext, useEffect, useMemo, useState } from 'react'
import * as RPopover from '@radix-ui/react-popover'
import { QueryClientContext, useQuery } from '@tanstack/react-query'
import { CheckCircle2, ChevronDown, Layers, Loader2, RefreshCw, Sparkles } from 'lucide-react'
import { tr, trf } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  computeProgressFromSources,
  getExamPatternMap,
  listQuestionSources,
  runTier1QuestionScan,
  syncQuestionSources,
  type ExamPatternGroup,
  type QuestionDistillationProgress,
  type QuestionSourceItem,
  type QuestionSourcesResponse,
} from '../../services/questionDistillationApi'
import { toast } from '../../ui/toast'
import { QuestionDisputePopover } from '../learning/QuestionDisputePopover'
import s from './questionDistillationPill.module.css'

export function useQuestionDistillationSources(
  materialId: number | null | undefined,
  chapterId?: number | null,
) {
  const validId = typeof materialId === 'number' && materialId > 0 ? materialId : null
  const validChapter = typeof chapterId === 'number' && chapterId > 0 ? chapterId : null
  return useQuery<QuestionSourcesResponse | null>({
    queryKey: ['question-distillation', 'sources', validId, validChapter ?? 'all'],
    enabled: validId !== null && typeof listQuestionSources === 'function',
    retry: false,
    staleTime: 20_000,
    queryFn: async () => {
      if (validId === null || typeof listQuestionSources !== 'function') return null
      try {
        return await listQuestionSources(validId, {
          chapterId: validChapter,
          quiet: true,
        })
      } catch {
        return null
      }
    },
  })
}

export interface QuestionDistillationPillProps {
  materialId: number
  chapterId?: number | null
  prefetched?: QuestionSourcesResponse | null
  patterns?: ExamPatternGroup[]
  compact?: boolean
  showWhenEmpty?: boolean
  className?: string
}

function sourcePreviewLabel(source: QuestionSourceItem): string {
  if (source.reserved_redacted) return tr('考核保留题')
  const raw = (source.stem ?? '').replace(/\s+/g, ' ').trim()
  if (!raw) return source.locator?.trim() || tr('未命名题源')
  return raw.length > 34 ? `${raw.slice(0, 34)}…` : raw
}

export function QuestionDistillationPill(props: QuestionDistillationPillProps) {
  if (props.prefetched !== undefined) {
    return <QuestionDistillationPillBody {...props} data={props.prefetched} />
  }
  return <QuestionDistillationPillFetched {...props} />
}

function QuestionDistillationPillFetched(props: QuestionDistillationPillProps) {
  const query = useQuestionDistillationSources(props.materialId, props.chapterId)
  return <QuestionDistillationPillBody {...props} data={query.data ?? null} />
}

function QuestionDistillationPillBody({
  materialId,
  chapterId = null,
  prefetched,
  patterns: injectedPatterns,
  data,
  compact = false,
  showWhenEmpty = false,
  className,
}: QuestionDistillationPillProps & { data: QuestionSourcesResponse | null }) {
  const qc = useContext(QueryClientContext)
  const [open, setOpen] = useState(false)
  const [patternsOpen, setPatternsOpen] = useState(false)
  const [fetchedPatterns, setFetchedPatterns] = useState<ExamPatternGroup[]>([])
  const [scanning, setScanning] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [overrideProgress, setOverrideProgress] = useState<QuestionDistillationProgress | null>(null)

  useEffect(() => {
    setOverrideProgress(null)
  }, [data])

  useEffect(() => {
    if (!open || injectedPatterns !== undefined || materialId <= 0 || typeof getExamPatternMap !== 'function') {
      return
    }
    let cancelled = false
    void getExamPatternMap({ materialId, quiet: true })
      .then(res => {
        if (!cancelled && Array.isArray(res?.patterns)) {
          setFetchedPatterns(res.patterns)
        }
      })
      .catch(() => {
        // Silently ignore if pattern map is unavailable
      })
    return () => {
      cancelled = true
    }
  }, [open, injectedPatterns, materialId])

  const topPatterns = (injectedPatterns ?? fetchedPatterns).slice(0, 3)

  const { progress, sources } = useMemo(() => {
    if (!data) {
      return { progress: overrideProgress, sources: [] as QuestionSourceItem[] }
    }
    const scopedSources = chapterId != null
      ? data.sources.filter(item => item.chapter_id === chapterId)
      : data.sources
    const derivedProgress = overrideProgress ?? (
      prefetched !== undefined && chapterId != null
        ? computeProgressFromSources(scopedSources)
        : data.progress
    )
    return { progress: derivedProgress, sources: scopedSources }
  }, [prefetched, data, chapterId, overrideProgress])

  const total = progress?.total_indexed ?? 0
  const pending = progress?.pending_scan ?? 0
  const disputed = progress?.disputed ?? 0
  const needsCheck = progress?.needs_check ?? 0
  const tier2Deep = progress?.tier2_deep ?? 0
  const scannedTotal = (progress?.tier1_scanned ?? 0) + tier2Deep
  const hasAlert = disputed > 0 || needsCheck > 0

  const refreshCache = async () => {
    if (qc) {
      await qc.invalidateQueries({ queryKey: ['question-distillation', 'sources', materialId] })
    }
  }

  const handleScan = async () => {
    if (scanning || syncing) return
    setScanning(true)
    try {
      const res = await runTier1QuestionScan(materialId, chapterId ?? undefined)
      setOverrideProgress(res.progress)
      toast.info(tr('题源轻扫完成'))
      await refreshCache()
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('题源轻扫失败，请稍后重试')))
    } finally {
      setScanning(false)
    }
  }

  const handleSync = async () => {
    if (syncing || scanning) return
    setSyncing(true)
    try {
      const res = await syncQuestionSources(materialId, chapterId ?? undefined)
      setOverrideProgress(res.progress)
      toast.info(trf('已同步 {0} 道题源', [res.synced_count]))
      await refreshCache()
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('同步题源失败，请稍后重试')))
    } finally {
      setSyncing(false)
    }
  }

  if (!progress && !showWhenEmpty) return null
  if (total === 0 && !showWhenEmpty && !scanning && !syncing) return null

  const tone = scanning || syncing
    ? 'scanning'
    : total > 0 && pending === 0 && !hasAlert
      ? 'done'
      : 'idle'

  const showInlineScan = !scanning && !syncing && pending > 0

  const label = scanning
    ? tr('轻扫中…')
    : syncing
      ? tr('同步中…')
      : total === 0
        ? tr('同步题源')
        : pending > 0
          ? trf('待轻扫 {0} 题', [pending])
          : trf('题源 {0} · 已轻扫 {1}', [total, scannedTotal])

  const tooltipParts = [
    trf('题源 {0}', [total]),
    trf('已轻扫 {0}', [scannedTotal]),
    ...(tier2Deep > 0 ? [trf('精析 {0}', [tier2Deep])] : []),
    ...(needsCheck > 0 ? [trf('待核验 {0}', [needsCheck])] : []),
    ...(disputed > 0 ? [trf('争议 {0}', [disputed])] : []),
  ]
  const tooltip = total > 0 ? tooltipParts.join(' · ') : tr('提取并索引本题库来源')

  return (
    <span
      className={className ? `${s.pillShell} ${className}` : s.pillShell}
      data-question-distillation-pill="true"
      data-tone={tone}
      data-compact={compact || undefined}
      data-no-action={(!showInlineScan) || undefined}
    >
      <RPopover.Root open={open} onOpenChange={setOpen}>
        <RPopover.Trigger asChild>
          <button
            type="button"
            className={s.pillTrigger}
            title={tooltip}
            aria-label={tooltip}
          >
            {scanning || syncing ? (
              <Loader2 size={compact ? 11 : 12} className={s.spin} aria-hidden />
            ) : tone === 'done' ? (
              <CheckCircle2 size={compact ? 11 : 12} strokeWidth={1.6} aria-hidden />
            ) : (
              <Layers size={compact ? 11 : 12} strokeWidth={1.5} aria-hidden />
            )}
            <span>{label}</span>
            {hasAlert && (
              <span
                className={s.warnDot}
                data-warning-dot="true"
                aria-label={tr('存在待核验或争议题目')}
              />
            )}
          </button>
        </RPopover.Trigger>

        <RPopover.Portal>
          <RPopover.Content
            side="bottom"
            align="start"
            sideOffset={6}
            collisionPadding={8}
            className={s.popover}
            role="dialog"
            aria-label={tr('题源索引状态')}
          >
            <div className={s.popHead}>
              <span className={s.popTitle}>{tr('题源蒸馏')}</span>
              <div className={s.popActions}>
                <button
                  type="button"
                  className={s.popBtn}
                  disabled={syncing || scanning}
                  onClick={() => void handleSync()}
                >
                  <RefreshCw size={11} className={syncing ? s.spin : undefined} aria-hidden />
                  <span>{tr('同步')}</span>
                </button>
                {total > 0 && (
                  <button
                    type="button"
                    className={`${s.popBtn} ${pending > 0 ? s.popBtnPrimary : ''}`}
                    disabled={scanning || syncing}
                    onClick={() => void handleScan()}
                  >
                    <Sparkles size={11} aria-hidden />
                    <span>{pending > 0 ? tr('一键轻扫') : tr('重扫')}</span>
                  </button>
                )}
              </div>
            </div>

            <div className={s.metricStrip}>
              <span className={s.metricChip}>{trf('题源 {0}', [total])}</span>
              <span className={s.metricChip}>{trf('已轻扫 {0}', [scannedTotal])}</span>
              {tier2Deep > 0 && <span className={s.metricChip}>{trf('精析 {0}', [tier2Deep])}</span>}
              {needsCheck > 0 && (
                <span className={s.metricChip} data-tone="warn">{trf('待核验 {0}', [needsCheck])}</span>
              )}
              {disputed > 0 && (
                <span className={s.metricChip} data-tone="warn">{trf('争议 {0}', [disputed])}</span>
              )}
            </div>

            {sources.length > 0 && (
              <div className={s.sourceList}>
                {sources.slice(0, 12).map((src, idx) => (
                  <div key={src.id} className={s.sourceRow}>
                    <span className={s.sourceText}>
                      <span className={s.sourceNo}>#{src.item_no || idx + 1}</span>
                      <span className={s.sourceStem}>{sourcePreviewLabel(src)}</span>
                    </span>
                    <QuestionDisputePopover
                      sourceId={src.id}
                      disputeState={src.dispute_state}
                      disputeNote={src.dispute_note}
                      compact
                      onUpdated={() => {
                        void refreshCache()
                      }}
                    />
                  </div>
                ))}
              </div>
            )}

            {topPatterns.length > 0 && (
              <div className={s.patternSection}>
                <button
                  type="button"
                  className={s.patternToggle}
                  aria-expanded={patternsOpen}
                  onClick={() => setPatternsOpen(prev => !prev)}
                >
                  <span>{tr('高频考法')}</span>
                  <span className={s.patternToggleRight}>
                    <span>{topPatterns.length}</span>
                    <ChevronDown
                      size={11}
                      strokeWidth={1.6}
                      className={s.patternChevron}
                      data-open={patternsOpen || undefined}
                      aria-hidden
                    />
                  </span>
                </button>
                {patternsOpen && (
                  <ul className={s.patternMiniList}>
                    {topPatterns.map(pat => (
                      <li key={pat.pattern_key} className={s.patternMiniRow}>
                        <span className={s.patternMiniTag}>{pat.capability_tag}</span>
                        {pat.year_coverage_label && (
                          <span className={s.patternMiniYear}>{pat.year_coverage_label}</span>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </RPopover.Content>
        </RPopover.Portal>
      </RPopover.Root>

      {showInlineScan && (
        <button
          type="button"
          className={s.inlineAction}
          disabled={scanning || syncing}
          onClick={() => void handleScan()}
        >
          {tr('一键轻扫')}
        </button>
      )}
    </span>
  )
}
