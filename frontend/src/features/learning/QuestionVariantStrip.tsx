import { useId, useState } from 'react'
import { ChevronDown, Compass, GitCompareArrows } from 'lucide-react'
import { tr, trf } from '../../i18n'
import s from './questionVariantStrip.module.css'

export interface QuestionVariantStripProps {
  isVariant?: boolean
  goal?: string | null
  changedConditions?: ReadonlyArray<string> | null
  keptConditions?: ReadonlyArray<string> | null
  expectedShift?: string | null
  revealExpectedShift?: boolean
  gradingMode?: string | null
  className?: string
}

function cleanList(items?: ReadonlyArray<string> | null): string[] {
  if (!Array.isArray(items)) return []
  return items.map(item => String(item ?? '').trim()).filter(Boolean)
}

export function QuestionVariantStrip({
  isVariant,
  goal,
  changedConditions,
  keptConditions,
  expectedShift,
  revealExpectedShift = false,
  gradingMode,
  className,
}: QuestionVariantStripProps) {
  const [open, setOpen] = useState(false)
  const panelId = useId()

  const changed = cleanList(changedConditions)
  const kept = cleanList(keptConditions)
  const shift = revealExpectedShift && typeof expectedShift === 'string' ? expectedShift.trim() : ''
  const showVariant = Boolean(isVariant || changed.length > 0)
  const showSelfCheck = gradingMode === 'guided_self_check'
  const hasDiff = changed.length > 0 || kept.length > 0 || shift.length > 0

  if (!showVariant && !showSelfCheck) return null

  const badgeLabel = changed.length > 1
    ? trf('最小反例 · 改动 {0} 个条件', [changed.length])
    : (changed.length === 1 || !goal || goal === 'minimal_counterfactual')
      ? tr('最小反例 · 仅改 1 个条件')
      : tr('变式练习')

  return (
    <div className={className ? `${s.wrap} ${className}` : s.wrap} data-question-variant-strip="true">
      <div className={s.row}>
        {showVariant && (
          <span className={s.variantBadge}>
            <GitCompareArrows size={11} strokeWidth={1.6} aria-hidden />
            <span>{badgeLabel}</span>
          </span>
        )}
        {showVariant && hasDiff && (
          <button
            type="button"
            className={s.toggleBtn}
            aria-expanded={open}
            aria-controls={panelId}
            onClick={() => setOpen(prev => !prev)}
          >
            <span>{open ? tr('收起改动条件') : tr('查看改动条件')}</span>
            <ChevronDown
              size={12}
              strokeWidth={1.6}
              className={s.chevron}
              data-open={open || undefined}
              aria-hidden
            />
          </button>
        )}
        {showSelfCheck && (
          <span className={s.selfCheckHint}>
            <Compass size={12} strokeWidth={1.5} aria-hidden />
            <span>{tr('无标准答案 · 引导自查')}</span>
          </span>
        )}
      </div>

      {showVariant && hasDiff && open && (
        <div id={panelId} className={s.diffPanel} data-variant-diff="open">
          {changed.length > 0 && (
            <p className={s.diffLine}>
              <span className={s.diffLabel} data-kind="changed">{tr('改了什么')}</span>
              <span className={s.diffValue}>{changed.join('；')}</span>
            </p>
          )}
          {kept.length > 0 && (
            <p className={s.diffLine}>
              <span className={s.diffLabel}>{tr('保持不变')}</span>
              <span className={s.diffValueMuted}>{kept.join('；')}</span>
            </p>
          )}
          {shift && (
            <p className={s.diffLine}>
              <span className={s.diffLabel}>{tr('预期变化')}</span>
              <span className={s.diffValueMuted}>{shift}</span>
            </p>
          )}
        </div>
      )}
    </div>
  )
}
