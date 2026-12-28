import { useState } from 'react'
import { Lightbulb } from 'lucide-react'
import { tr } from '../../i18n'
import type { P1ScaffoldHint } from '../../services/questionDistillationApi'
import s from './questionScaffoldHint.module.css'

export interface QuestionScaffoldHintProps {
  scaffoldHint?: P1ScaffoldHint | null
  onRequestHint?: (skillKey: string, hintIndex: number) => void
  onOptOut?: (skillKey: string) => void
  className?: string
}

export function QuestionScaffoldHint({
  scaffoldHint,
  onRequestHint,
  onOptOut,
  className,
}: QuestionScaffoldHintProps) {
  const [dismissed, setDismissed] = useState(false)
  const [revealedCount, setRevealedCount] = useState(0)

  if (!scaffoldHint) return null

  const onDemandHints = Array.isArray(scaffoldHint.on_demand_hints)
    ? scaffoldHint.on_demand_hints.map(item => String(item ?? '').trim()).filter(Boolean)
    : []
  const hintText = String(scaffoldHint.hint_text ?? '').trim()

  if (scaffoldHint.routine_reminders_paused && onDemandHints.length === 0) {
    return null
  }

  const effectiveMode: P1ScaffoldHint['ui_hint_mode'] = scaffoldHint.routine_reminders_paused
    ? 'on_demand_only'
    : scaffoldHint.ui_hint_mode

  if (effectiveMode === 'line') {
    if (dismissed || !hintText) return null
    return (
      <div
        className={className ? `${s.wrap} ${className}` : s.wrap}
        data-scaffold-hint="line"
      >
        <div className={s.lineRow}>
          <span className={s.lineContent}>
            <Lightbulb size={12} strokeWidth={1.5} className={s.lineIcon} aria-hidden />
            <span>{hintText}</span>
          </span>
          <button
            type="button"
            className={s.optOutBtn}
            onClick={() => {
              setDismissed(true)
              onOptOut?.(scaffoldHint.skill_key)
            }}
          >
            {tr('自己来')}
          </button>
        </div>
      </div>
    )
  }

  if (effectiveMode === 'chip') {
    const chipText = hintText || tr('先核对条件')
    return (
      <div
        className={className ? `${s.wrap} ${className}` : s.wrap}
        data-scaffold-hint="chip"
      >
        <span className={s.chip}>{chipText}</span>
      </div>
    )
  }

  // on_demand_only: render 0 default hint lines; reveal 1 hint at a time when clicked
  if (onDemandHints.length === 0) return null
  const canRevealMore = revealedCount < onDemandHints.length

  return (
    <div
      className={className ? `${s.wrap} ${className}` : s.wrap}
      data-scaffold-hint="on_demand_only"
    >
      <div className={s.onDemandWrap}>
        {revealedCount > 0 && (
          <ul className={s.revealedList}>
            {onDemandHints.slice(0, revealedCount).map((text, idx) => (
              <li key={idx} className={s.revealedItem}>
                <Lightbulb size={12} strokeWidth={1.5} className={s.lineIcon} aria-hidden />
                <span>{text}</span>
              </li>
            ))}
          </ul>
        )}
        {canRevealMore && (
          <div className={s.onDemandBar}>
            <button
              type="button"
              className={s.needHintBtn}
              onClick={() => {
                const nextIndex = revealedCount
                setRevealedCount(prev => Math.min(prev + 1, onDemandHints.length))
                onRequestHint?.(scaffoldHint.skill_key, nextIndex)
              }}
            >
              <Lightbulb size={11} strokeWidth={1.5} aria-hidden />
              <span>{revealedCount === 0 ? tr('需要提示') : tr('再看一条提示')}</span>
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
