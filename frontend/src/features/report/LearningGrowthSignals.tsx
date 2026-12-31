import { tr, trf } from '../../i18n'
import type { P1ReportSignals } from '../../services/questionDistillationApi'
import s from './learningGrowthSignals.module.css'

export interface LearningGrowthSignalsProps {
  signals?: P1ReportSignals | null
  className?: string
}

export function LearningGrowthSignals({
  signals,
  className,
}: LearningGrowthSignalsProps) {
  if (!signals || !signals.has_comparable_data) return null

  const tiles: Array<{ key: string; label: string; value: string }> = []

  if (signals.independent_opportunities > 0) {
    tiles.push({
      key: 'independent',
      label: tr('独立完成'),
      value: trf('{0} / {1} 题', [
        signals.independent_completed,
        signals.independent_opportunities,
      ]),
    })
  }

  if (signals.retest_48h_total > 0) {
    tiles.push({
      key: 'retest',
      label: tr('48 小时后复测通过'),
      value: trf('{0} / {1} 项', [
        signals.retest_48h_passed,
        signals.retest_48h_total,
      ]),
    })
  }

  if (signals.novel_transfer_passed > 0) {
    tiles.push({
      key: 'transfer',
      label: tr('换场景独立通过'),
      value: trf('{0} 项', [signals.novel_transfer_passed]),
    })
  }

  if (tiles.length === 0) return null

  return (
    <div
      className={className ? `${s.grid} ${className}` : s.grid}
      data-learning-growth-signals="true"
      aria-label={tr('学习独立性信号')}
    >
      {tiles.slice(0, 3).map(tile => (
        <div key={tile.key} className={s.tile} data-signal-tile={tile.key}>
          <span className={s.label}>{tile.label}</span>
          <strong className={s.value}>{tile.value}</strong>
        </div>
      ))}
    </div>
  )
}
