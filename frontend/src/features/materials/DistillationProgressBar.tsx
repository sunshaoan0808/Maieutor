import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, Clock3, Loader2, Play, RotateCw, Sparkles } from 'lucide-react'
import { tr, trf } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  getMaterialDistillation,
  triggerMaterialDistillation,
  type BookDistillationProgress,
  type ChapterDistillationProgress,
  type MaterialDistillationOverview,
} from '../../services/materialApi'
import { toast } from '../../ui'
import s from './distillationProgress.module.css'

export function useMaterialDistillation(materialId: number | null | undefined) {
  const validId = typeof materialId === 'number' && materialId > 0 ? materialId : null
  return useQuery<MaterialDistillationOverview | null>({
    queryKey: ['material', 'distillation', validId],
    enabled: validId !== null && typeof getMaterialDistillation === 'function',
    queryFn: async () => {
      if (validId === null || typeof getMaterialDistillation !== 'function') return null
      return getMaterialDistillation(validId)
    },
    staleTime: 10_000,
    refetchInterval: query => (query.state.data?.progress?.is_active ? 4_000 : false),
  })
}

function statusTone(status: string): 'done' | 'active' | 'warn' | 'idle' {
  if (status === 'completed') return 'done'
  if (status === 'running' || status === 'queued' || status === 'queued_priority') return 'active'
  if (status === 'failed' || status === 'needs_review' || status === 'scanned' || status === 'scanned_only') return 'warn'
  return 'idle'
}

function statusBadgeText(status: string): string {
  switch (status) {
    case 'completed':
      return tr('已完成')
    case 'running':
      return tr('蒸馏中')
    case 'queued_priority':
      return tr('优先排队')
    case 'queued':
      return tr('排队中')
    case 'partial':
      return tr('部分完成')
    case 'needs_review':
      return tr('待核对')
    case 'failed':
      return tr('未完成')
    case 'scanned':
    case 'scanned_only':
      return tr('纯扫描页')
    default:
      return tr('未开始')
  }
}

function StatusIcon({ status, size = 13 }: { status: string; size?: number }) {
  if (status === 'completed') return <CheckCircle2 size={size} strokeWidth={1.7} aria-hidden />
  if (status === 'running') return <Loader2 size={size} strokeWidth={1.7} className={s.spin} aria-hidden />
  if (status === 'queued' || status === 'queued_priority') return <Clock3 size={size} strokeWidth={1.7} aria-hidden />
  return <Sparkles size={size} strokeWidth={1.6} aria-hidden />
}

export function BookDistillationBar({
  materialId,
  data: externalData,
}: {
  materialId: number
  data?: MaterialDistillationOverview | null
}) {
  const qc = useQueryClient()
  const query = useMaterialDistillation(externalData === undefined ? materialId : null)
  const overview = externalData !== undefined ? externalData : query.data
  const book: BookDistillationProgress | undefined = overview?.progress?.book
  const docRole = overview?.progress?.doc_role ?? 'textbook'
  const [triggering, setTriggering] = useState(false)

  if (!book) return null
  if (docRole !== 'exam' && book.total_chapters === 0 && book.scanned_chapters === 0 && book.status === 'idle') {
    return null
  }

  const tone = statusTone(book.status)
  const isActive = book.status === 'running' || book.status === 'queued'
  const pct = Math.max(0, Math.min(100, Math.round(book.percent)))

  const handleTriggerBook = async () => {
    if (triggering || typeof triggerMaterialDistillation !== 'function') return
    setTriggering(true)
    try {
      const next = await triggerMaterialDistillation(materialId)
      qc.setQueryData(['material', 'distillation', materialId], next)
      toast.info(
        next.queued_count > 0
          ? trf('已加入后台全书蒸馏队列（共 {0} 项），正在按章处理', [next.queued_count])
          : tr('全书蒸馏任务已在队列中，稍后将自动刷新进度'),
      )
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('触发全书蒸馏失败，请稍后重试')))
    } finally {
      setTriggering(false)
    }
  }

  const countText =
    docRole === 'exam'
      ? `${pct}%`
      : book.total_chapters > 0
        ? `${book.distilled_chapters}/${book.total_chapters} ${tr('章')} · ${pct}%`
        : `${pct}%`

  return (
    <div className={s.bookCard} role="region" aria-label={tr('整本书知识蒸馏进度')}>
      <div className={s.headerRow}>
        <div className={s.titleGroup}>
          <StatusIcon status={book.status} size={15} />
          <span>{docRole === 'exam' ? tr('试卷套路蒸馏进度') : tr('整本书知识蒸馏进度')}</span>
          <span className={s.statusPill} data-tone={tone}>
            {statusBadgeText(book.status)}
          </span>
        </div>
        <div className={s.metaRight}>
          <span className={`${s.pctText} mx-num`}>{countText}</span>
          {book.can_trigger && (
            <button
              type="button"
              className={s.triggerBtn}
              disabled={triggering}
              onClick={() => void handleTriggerBook()}
            >
              {triggering ? (
                <Loader2 size={12} className={s.spin} aria-hidden />
              ) : book.status === 'failed' ? (
                <RotateCw size={12} strokeWidth={1.6} aria-hidden />
              ) : (
                <Play size={11} strokeWidth={1.7} aria-hidden />
              )}
              <span>
                {book.status === 'failed'
                  ? tr('重试蒸馏')
                  : book.distilled_chapters > 0
                    ? tr('补全其余章节')
                    : tr('开始全书蒸馏')}
              </span>
            </button>
          )}
        </div>
      </div>

      <div
        className={s.track}
        role="progressbar"
        aria-label={docRole === 'exam' ? tr('试卷套路蒸馏进度') : tr('整本书知识蒸馏进度')}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
      >
        <div
          className={s.fill}
          data-tone={tone}
          data-active={isActive ? 'true' : undefined}
          style={{ width: `${Math.max(pct, isActive ? 8 : 0)}%` }}
        />
      </div>

      <div className={s.captionRow}>
        <span>{book.label}</span>
        {book.detail && <span>{book.detail}</span>}
      </div>
    </div>
  )
}

export function ChapterDistillationBar({
  materialId,
  chapterId,
  variant = 'inline',
  data: externalData,
  showBookSummary = false,
}: {
  materialId: number
  chapterId: number
  variant?: 'inline' | 'card' | 'pill'
  data?: MaterialDistillationOverview | null
  showBookSummary?: boolean
}) {
  const qc = useQueryClient()
  const query = useMaterialDistillation(externalData === undefined ? materialId : null)
  const overview = externalData !== undefined ? externalData : query.data
  const chapter: ChapterDistillationProgress | undefined = overview?.progress?.chapters_by_id?.[String(chapterId)]
  const book: BookDistillationProgress | undefined = overview?.progress?.book
  const [triggering, setTriggering] = useState(false)

  if (!chapter) return null

  const tone = statusTone(chapter.status)
  const isActive = chapter.status === 'running' || chapter.status === 'queued' || chapter.status === 'queued_priority'
  const pct = Math.max(0, Math.min(100, Math.round(chapter.percent)))

  const handleTriggerChapter = async () => {
    if (triggering || typeof triggerMaterialDistillation !== 'function') return
    setTriggering(true)
    try {
      const next = await triggerMaterialDistillation(materialId, chapterId)
      qc.setQueryData(['material', 'distillation', materialId], next)
      toast.info(tr('已将本章提到优先蒸馏队列，通常 10～20 秒完成'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('触发本章蒸馏失败，请稍后重试')))
    } finally {
      setTriggering(false)
    }
  }

  if (variant === 'pill') {
    const shortText =
      chapter.status === 'completed'
        ? tr('本章已蒸馏')
        : chapter.status === 'running'
          ? `${tr('本章蒸馏中')} ${pct}%`
          : chapter.status === 'queued_priority'
            ? tr('本章优先排队中')
            : chapter.status === 'queued'
              ? tr('本章排队中')
              : chapter.status === 'scanned'
                ? tr('扫描页待 OCR')
                : tr('本章待蒸馏')
    const tooltip = book && book.total_chapters > 0
      ? `${tr('本章')}：${chapter.label}｜${tr('全书')}：${book.distilled_chapters}/${book.total_chapters} ${tr('章')}（${book.percent}%）`
      : `${tr('本章')}：${chapter.label}`

    return (
      <span className={s.pill} data-tone={tone} title={tooltip}>
        <StatusIcon status={chapter.status} size={11} />
        <span>{shortText}</span>
        <span
          className={s.trackXs}
          role="progressbar"
          aria-label={tr('本章知识蒸馏进度')}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
        >
          <span
            className={s.fill}
            data-tone={tone}
            data-active={isActive ? 'true' : undefined}
            style={{ width: `${Math.max(pct, isActive ? 16 : 0)}%`, display: 'block' }}
          />
        </span>
      </span>
    )
  }

  if (variant === 'card') {
    return (
      <div className={s.chapterCard} aria-label={tr('本章知识蒸馏进度')}>
        <div className={s.headerRow}>
          <div className={s.titleGroup}>
            <StatusIcon status={chapter.status} size={14} />
            <span>{tr('本章知识蒸馏进度')}</span>
            <span className={s.statusPill} data-tone={tone}>
              {statusBadgeText(chapter.status)}
            </span>
          </div>
          <div className={s.metaRight}>
            <span className={`${s.pctText} mx-num`}>{pct}%</span>
            {chapter.can_trigger && (
              <button
                type="button"
                className={s.triggerBtn}
                disabled={triggering}
                onClick={() => void handleTriggerChapter()}
              >
                {triggering ? (
                  <Loader2 size={11} className={s.spin} aria-hidden />
                ) : (
                  <Play size={10} strokeWidth={1.7} aria-hidden />
                )}
                <span>{chapter.status === 'queued' ? tr('插队优先蒸馏') : tr('优先蒸馏本章')}</span>
              </button>
            )}
          </div>
        </div>

        <div
          className={s.track}
          role="progressbar"
          aria-label={tr('本章知识蒸馏进度')}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
        >
          <div
            className={s.fill}
            data-tone={tone}
            data-active={isActive ? 'true' : undefined}
            style={{ width: `${Math.max(pct, isActive ? 10 : 0)}%` }}
          />
        </div>

        <div className={s.captionRow}>
          <span>{chapter.label}</span>
        </div>

        {showBookSummary && book && book.total_chapters > 0 && (
          <div className={s.bookSubLine}>
            <span>
              {tr('整本书进度')}：{book.distilled_chapters}/{book.total_chapters} {tr('章')}（
              <span className="mx-num">{book.percent}%</span>）
            </span>
            <span>{book.detail || book.label}</span>
          </div>
        )}
      </div>
    )
  }

  // Default: compact inline progress bar inside a book's chapter roadmap row
  return (
    <div className={s.inlineRow}>
      <span className={s.inlineLabel} data-tone={tone}>
        <StatusIcon status={chapter.status} size={12} />
        <span>{tr('本章蒸馏')}</span>
      </span>
      <div
        className={s.trackSm}
        role="progressbar"
        aria-label={trf('「{0}」蒸馏进度', [chapter.title])}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
      >
        <div
          className={s.fill}
          data-tone={tone}
          data-active={isActive ? 'true' : undefined}
          style={{ width: `${Math.max(pct, isActive ? 14 : 0)}%` }}
        />
      </div>
      <span className="mx-num">{pct}%</span>
      <span>{chapter.label}</span>
      {chapter.can_trigger && (
        <button
          type="button"
          className={s.triggerBtn}
          disabled={triggering}
          onClick={() => void handleTriggerChapter()}
        >
          {triggering ? (
            <Loader2 size={11} className={s.spin} aria-hidden />
          ) : (
            <Play size={10} strokeWidth={1.7} aria-hidden />
          )}
          <span>{chapter.status === 'queued' ? tr('优先蒸') : tr('蒸馏本章')}</span>
        </button>
      )}
    </div>
  )
}
