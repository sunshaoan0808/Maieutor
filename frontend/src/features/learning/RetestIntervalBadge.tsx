import { CheckCircle2, Clock } from 'lucide-react'
import { tr, trf } from '../../i18n'
import type { P1RetestStatus } from '../../services/questionDistillationApi'
import s from './retestIntervalBadge.module.css'

export interface RetestIntervalBadgeProps {
  status?: P1RetestStatus | null
  compact?: boolean
  className?: string
}

export function RetestIntervalBadge({
  status,
  compact = false,
  className,
}: RetestIntervalBadgeProps) {
  if (!status) return null

  const isIndependentReady = status.meets_48h_no_help === true
  const isTooEarly = !isIndependentReady && status.status === 'too_early'
  const tone = isIndependentReady ? 'ready' : isTooEarly ? 'early' : 'unknown'

  const label = isIndependentReady
    ? tr('独立复测')
    : isTooEarly
      ? typeof status.elapsed_utc_hours === 'number' && Number.isFinite(status.elapsed_utc_hours)
        ? trf('距上次提示 {0} 小时', [Math.max(0, Math.round(status.elapsed_utc_hours))])
        : tr('间隔未满 48 小时')
      : tr('间隔待确认')

  const thenText = typeof status.then_summary === 'string' ? status.then_summary.trim() : ''
  const nowText = typeof status.now_summary === 'string' ? status.now_summary.trim() : ''
  const showComparison = !compact && Boolean(thenText && nowText)

  if (!showComparison) {
    return (
      <span
        className={className ? `${s.badge} ${className}` : s.badge}
        data-retest-interval-badge="true"
        data-tone={tone}
      >
        {isIndependentReady ? (
          <CheckCircle2 size={11} strokeWidth={1.6} aria-hidden />
        ) : (
          <Clock size={11} strokeWidth={1.5} aria-hidden />
        )}
        <span>{label}</span>
      </span>
    )
  }

  return (
    <div
      className={className ? `${s.wrap} ${className}` : s.wrap}
      data-retest-interval-badge="true"
      data-tone={tone}
    >
      <span className={s.badge} data-tone={tone}>
        {isIndependentReady ? (
          <CheckCircle2 size={11} strokeWidth={1.6} aria-hidden />
        ) : (
          <Clock size={11} strokeWidth={1.5} aria-hidden />
        )}
        <span>{label}</span>
      </span>
      <div className={s.comparison} aria-label={tr('复测对比')}>
        <p className={s.compLine}>
          <span className={s.compLabel}>{tr('上次')}</span>
          <span className={s.compText}>{thenText}</span>
        </p>
        <p className={s.compLine}>
          <span className={s.compLabel}>{tr('这次')}</span>
          <span className={s.compTextNow}>{nowText}</span>
        </p>
      </div>
    </div>
  )
}
