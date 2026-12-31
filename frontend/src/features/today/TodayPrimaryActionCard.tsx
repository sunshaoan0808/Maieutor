import { useRef, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, BookOpenCheck, Check, ChevronDown, Clock, Compass, History, RotateCcw, Shuffle, SlidersHorizontal, Sparkles, Target, Timer } from 'lucide-react'
import { Badge, Button, Skeleton } from '../../ui'
import { tr, trf } from '../../i18n'
import type { TodayPrimaryActionParams, TodayPrimaryActionResponse } from '../../services/todayApi'
import type { P1RetestStatus } from '../../services/questionDistillationApi'
import { RetestIntervalBadge } from '../learning/RetestIntervalBadge'
import { apiFetch } from '../../services/apiClient'
import s from './today.module.css'

function extractRetestStatus(raw: unknown): P1RetestStatus | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const candidate = raw as Partial<P1RetestStatus>
  if (candidate.status !== 'ready_48h' && candidate.status !== 'too_early' && candidate.status !== 'unknown') {
    return null
  }
  return {
    status: candidate.status,
    meets_48h_no_help: Boolean(candidate.meets_48h_no_help),
    elapsed_utc_hours: typeof candidate.elapsed_utc_hours === 'number' ? candidate.elapsed_utc_hours : null,
    badge_label: typeof candidate.badge_label === 'string' ? candidate.badge_label : '',
    then_summary: typeof candidate.then_summary === 'string' ? candidate.then_summary : null,
    now_summary: typeof candidate.now_summary === 'string' ? candidate.now_summary : null,
  }
}

export interface TodayPrimaryActionCardProps {
  data?: TodayPrimaryActionResponse
  loading: boolean
  adjusting?: boolean
  adjustment?: TodayPrimaryActionParams
  onAdjust?: (next: TodayPrimaryActionParams) => void
  onResetAdjustment?: () => void
  onEditNextFocus?: () => void
  onViewBasis?: () => void
  retestStatus?: P1RetestStatus | null
}

export function TodayPrimaryActionCard({
  data,
  loading,
  adjusting = false,
  adjustment,
  onAdjust,
  onResetAdjustment,
  onEditNextFocus,
  onViewBasis,
  retestStatus,
}: TodayPrimaryActionCardProps) {
  const navigate = useNavigate()
  const [adjustOpen, setAdjustOpen] = useState(false)
  const [basisOpen, setBasisOpen] = useState(false)
  const adjustButton = useRef<HTMLButtonElement>(null)
  const basisButton = useRef<HTMLButtonElement>(null)

  if (loading && !data) {
    return (
      <section className={s.primaryHero} aria-busy="true" aria-label={tr('今日主行动')}>
        <Skeleton width={96} height={22} radius={999} />
        <Skeleton width="62%" height={28} style={{ marginTop: 12 }} />
        <Skeleton width="84%" height={16} style={{ marginTop: 10 }} />
        <Skeleton width={132} height={40} radius={999} style={{ marginTop: 18 }} />
      </section>
    )
  }

  const action = data?.primary_action
  if (!action) return null

  const counts = data?.counts
  const actionId = typeof action.meta?.action_id === 'string' ? action.meta.action_id : null
  const resolvedRetestStatus =
    action.retest_status
    ?? extractRetestStatus(action.meta?.retest_status)
    ?? retestStatus
    ?? null
  const hasRetestComparison = Boolean(
    resolvedRetestStatus?.then_summary?.trim() && resolvedRetestStatus?.now_summary?.trim(),
  )
  const applied = data?.adjustment_applied
  const isAdjusted = Boolean(
    applied?.adjusted ||
      adjustment?.available_minutes != null ||
      adjustment?.exclude_action_id ||
      adjustment?.skip_review_today ||
      adjustment?.goal_id != null,
  )
  const isTenMin = adjustment?.available_minutes === 10
  const isSkipReview = Boolean(adjustment?.skip_review_today)
  const basisText = data?.reason || action.handoff
  const briefFocus = data?.evidence?.rolling_brief_focus
  const summary = isAdjusted && !adjusting && (applied?.fallback_note || applied?.summary)
  const reset = isAdjusted && onResetAdjustment && (
    <Button
      variant="ghost"
      size="sm"
      icon={<RotateCcw />}
      aria-disabled={adjusting}
      className={s.resetAdjustment}
      onClick={() => {
        adjustButton.current?.focus()
        onResetAdjustment()
      }}
    >
      {tr('恢复默认')}
    </Button>
  )

  const badgeTone =
    action.kind === 'due_retest'
      ? 'evidence'
      : action.kind === 'continue_chapter'
        ? 'ink'
        : 'neutral'
  const Icon =
    action.kind === 'due_retest'
      ? BookOpenCheck
      : action.kind === 'continue_chapter'
        ? Sparkles
        : Compass

  const handlePrimaryStart = () => {
    if (actionId && typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      const startPayload: Record<string, unknown> = {
        action_id: actionId,
        request_id: crypto.randomUUID(),
      }
      if (typeof adjustment?.available_minutes === 'number') {
        startPayload.available_minutes = adjustment.available_minutes
      }
      if (adjustment?.exclude_action_id) {
        startPayload.exclude_action_id = adjustment.exclude_action_id
      }
      if (adjustment?.skip_review_today) {
        startPayload.skip_review_today = true
      }
      if (typeof adjustment?.goal_id === 'number') {
        startPayload.goal_id = adjustment.goal_id
      }
      void apiFetch('/api/today/primary-action/start', {
        method: 'POST',
        quiet: true,
        body: JSON.stringify(startPayload),
      }).catch(() => undefined)
    }
    if (action.route) {
      navigate(action.route)
    }
  }

  return (
    <section
      className={s.primaryHero}
      data-kind={action.kind}
      data-adjusted={isAdjusted ? 'true' : undefined}
      aria-busy={adjusting}
      aria-label={tr('今日唯一主行动')}
      onKeyDown={event => {
        if (event.key !== 'Escape' || event.defaultPrevented || !adjustOpen) return
        event.preventDefault()
        event.stopPropagation()
        if (basisOpen) {
          setBasisOpen(false)
          basisButton.current?.focus()
        } else {
          setAdjustOpen(false)
          adjustButton.current?.focus()
        }
      }}
    >
      <StudyIllustration />
      <div className={s.primaryHeroTop}>
        <Badge tone={badgeTone} icon={<Icon aria-hidden />}>
          {action.badge}
        </Badge>
        {typeof action.estimated_minutes === 'number' && action.estimated_minutes > 0 && (
          <span className={s.primaryHeroEta}>
            <Clock size={12} aria-hidden />
            {trf('约 {0} 分钟', [action.estimated_minutes])}
          </span>
        )}
        {counts && counts.total_due > 0 && action.kind === 'due_retest' && (
          <span className={s.primaryHeroCount}>
            {trf('当前到期 {0} 项', [counts.total_due])}
          </span>
        )}
        {resolvedRetestStatus && !hasRetestComparison && (
          <RetestIntervalBadge status={resolvedRetestStatus} compact />
        )}
      </div>

      <h2 className={s.primaryHeroTitle} aria-live="polite">{action.title}</h2>
      <p className={s.primaryHeroHandoff}>{action.handoff}</p>
      {resolvedRetestStatus && hasRetestComparison && (
        <RetestIntervalBadge status={resolvedRetestStatus} />
      )}

      <div className={s.primaryHeroActions}>
        <Button
          variant="primary"
          size="lg"
          iconRight={<ArrowRight />}
          disabled={!action.route}
          loading={adjusting}
          onClick={handlePrimaryStart}
        >
          {action.cta}
        </Button>

        <Button
          ref={adjustButton}
          variant={adjustOpen ? 'soft' : 'ghost'}
          icon={<SlidersHorizontal size={14} />}
          iconRight={<ChevronDown className={s.disclosure} aria-hidden />}
          aria-expanded={adjustOpen}
          aria-controls="today-primary-adjust-panel"
          onClick={() => {
            setAdjustOpen(open => !open)
            setBasisOpen(false)
          }}
        >
          {tr('调整')}
        </Button>
      </div>

      <ActionDisclosure id="today-primary-adjust-panel" label={tr('快速调整今日主行动')} open={adjustOpen}>
        <div className={s.adjustPanel}>
          <Button
            size="sm"
            variant={isTenMin ? 'soft' : 'secondary'}
            icon={isTenMin ? <Check /> : <Timer />}
            aria-pressed={isTenMin}
            aria-disabled={adjusting}
            onClick={() =>
              onAdjust?.({
                ...adjustment,
                available_minutes: isTenMin ? null : 10,
              })
            }
          >
            {tr('只有 10 分钟')}
          </Button>

          <Button
            size="sm"
            variant="secondary"
            icon={<Shuffle />}
            disabled={!actionId}
            aria-disabled={adjusting || !actionId}
            onClick={() => {
              if (!actionId) return
              onAdjust?.({
                ...adjustment,
                exclude_action_id: actionId,
              })
            }}
          >
            {tr('换一个')}
          </Button>

          <Button
            size="sm"
            variant={isSkipReview ? 'soft' : 'secondary'}
            icon={isSkipReview ? <Check /> : <History />}
            aria-pressed={isSkipReview}
            aria-disabled={adjusting}
            onClick={() =>
              onAdjust?.({
                ...adjustment,
                skip_review_today: !isSkipReview,
              })
            }
          >
            {tr('先不复习')}
          </Button>

          <Button
            size="sm"
            variant="secondary"
            icon={<Target />}
            aria-disabled={adjusting}
            onClick={() => {
              onEditNextFocus?.()
            }}
          >
            {tr('改下次重点')}
          </Button>
          <Button
            size="sm"
            ref={basisButton}
            variant="ghost"
            className={s.basisToggle}
            iconRight={<ChevronDown className={s.disclosure} aria-hidden />}
            aria-expanded={basisOpen}
            aria-controls="today-primary-basis"
            onClick={() => {
              setBasisOpen(open => !open)
              onViewBasis?.()
            }}
          >
            {basisOpen ? tr('收起依据') : tr('查看依据')}
          </Button>
        </div>
      </ActionDisclosure>
      <ActionDisclosure id="today-primary-basis" label={tr('主行动依据')} open={basisOpen}>
        <div className={s.actionBasis}>
          <p>{basisText}</p>
          {briefFocus && briefFocus !== action.handoff && briefFocus !== basisText && <p>{briefFocus}</p>}
          {counts && counts.total_due > 0 && (
            <p>{trf('当前课程有 {0} 项待复习，今天可以先做这一件。', [counts.total_due])}</p>
          )}
        </div>
      </ActionDisclosure>
      {(reset || summary) && (
        <div className={s.adjustResult}>
          {reset}
          {summary && <p role="status" className={s.adjustSummary}>{summary}</p>}
        </div>
      )}
    </section>
  )
}

// Keep the grid mounted so reversing a disclosure continues from its current height.
function ActionDisclosure({ id, label, open, children }: {
  id: string
  label: string
  open: boolean
  children: ReactNode
}) {
  return (
    <div
      id={id}
      role="region"
      aria-label={label}
      aria-hidden={!open}
      ref={node => { if (node) node.inert = !open }}
      className={s.actionDisclosure}
    >
      <div>{children}</div>
    </div>
  )
}

/** A book at sunrise, echoing the Today icon. Only shown when the text has room. */
function StudyIllustration() {
  return (
    <svg className={s.studyIllustration} viewBox="0 0 220 148" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <g opacity=".5" strokeDasharray="1 5">
        <path d="M45 91a65 65 0 0 1 130 0" />
        <path d="M56 91a54 54 0 0 1 108 0" />
      </g>
      <g className={s.sunrise}>
        <circle cx="110" cy="69" r="22" fill="var(--mx-live-soft)" stroke="var(--mx-live)" />
        <path d="M110 34v5m-24 2 4 5m40 0 4-5M78 55l5 2m54 0 5-2" />
      </g>
      <path opacity=".45" d="M14 116h192M28 122h157m-117 5h78" />
      <path fill="var(--mx-sunken)" d="M110 81Q82 65 37 71L22 113q46-6 83 4h10q37-10 83-4l-15-42q-45-6-73 10Z" />
      <path fill="var(--mx-raised)" d="M110 80Q84 60 42 65l-12 43q47-6 80 8 33-14 80-8l-12-43q-42-5-68 15Z" />
      <path fill="var(--mx-surface)" d="M110 79Q83 55 49 60l-10 42q43-4 71 14 28-18 71-14l-10-42q-34-5-61 19Z" />
      <path d="M110 79v36" />
      <path opacity=".55" d="M58 72q22 0 40 11M56 80q22 0 42 10m-44-2q15 0 26 4m42-9q18-11 40-11m-40 18q20-10 42-10m-42 18q12-6 22-8" />
      <path d="M147 60q5-1 10-1l5 31-6-4-5 6Z" fill="var(--mx-live)" stroke="none" />
    </svg>
  )
}
