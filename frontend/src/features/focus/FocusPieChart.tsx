import { useMemo, useState } from 'react'
import { formatFocusMinutes } from './focusStatsModel'
import type { FocusPieSlice } from './focusTodoSets'
import s from './focusPieChart.module.css'

const PALETTE = [
  'oklch(0.56 0.16 27)',
  'oklch(0.52 0.11 164)',
  'oklch(0.46 0.12 258)',
  'oklch(0.62 0.14 68)',
  'oklch(0.56 0.11 300)',
  'oklch(0.58 0.09 215)',
  'oklch(0.65 0.13 95)',
  'oklch(0.54 0.06 40)',
] as const

function polarToCartesian(cx: number, cy: number, r: number, angleDeg: number) {
  const rad = ((angleDeg - 90) * Math.PI) / 180
  return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) }
}

function donutArcPath(
  cx: number,
  cy: number,
  outerR: number,
  innerR: number,
  startDeg: number,
  endDeg: number,
): string {
  const sweep = Math.max(0.5, endDeg - startDeg)
  const large = sweep > 180 ? 1 : 0
  const p1 = polarToCartesian(cx, cy, outerR, startDeg)
  const p2 = polarToCartesian(cx, cy, outerR, startDeg + sweep)
  const p3 = polarToCartesian(cx, cy, innerR, startDeg + sweep)
  const p4 = polarToCartesian(cx, cy, innerR, startDeg)
  return [
    `M ${p1.x.toFixed(2)} ${p1.y.toFixed(2)}`,
    `A ${outerR} ${outerR} 0 ${large} 1 ${p2.x.toFixed(2)} ${p2.y.toFixed(2)}`,
    `L ${p3.x.toFixed(2)} ${p3.y.toFixed(2)}`,
    `A ${innerR} ${innerR} 0 ${large} 0 ${p4.x.toFixed(2)} ${p4.y.toFixed(2)}`,
    'Z',
  ].join(' ')
}

export interface FocusPieChartProps {
  items: FocusPieSlice[]
  totalMinutes: number
  compact?: boolean
  en?: boolean
  emptyText?: string
  ariaLabel?: string
}

export function FocusPieChart({
  items,
  totalMinutes,
  compact = false,
  en = false,
  emptyText,
  ariaLabel,
}: FocusPieChartProps) {
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [lockedId, setLockedId] = useState<string | null>(null)

  const positive = useMemo(() => items.filter(i => i.minutes > 0), [items])
  const effectiveTotal = useMemo(
    () => (totalMinutes > 0 ? totalMinutes : positive.reduce((sum, item) => sum + item.minutes, 0)),
    [totalMinutes, positive],
  )

  const activeId = hoveredId ?? (lockedId && positive.some(i => i.id === lockedId) ? lockedId : null)
  const activeItem = positive.find(i => i.id === activeId) ?? null

  const arcs = useMemo(() => {
    if (positive.length === 0 || effectiveTotal <= 0) return []
    const gapDeg = positive.length > 1 ? 1.8 : 0
    let cursor = 0
    return positive.map((item, idx) => {
      const share = item.minutes / effectiveTotal
      const rawSpan = share * 360
      const startDeg = cursor + gapDeg / 2
      const spanDeg = Math.max(2, rawSpan - gapDeg)
      cursor += rawSpan
      return {
        ...item,
        color: item.color || PALETTE[idx % PALETTE.length],
        startDeg,
        endDeg: startDeg + spanDeg,
        isFullCircle: positive.length === 1,
      }
    })
  }, [positive, effectiveTotal])

  if (positive.length === 0 || effectiveTotal <= 0) {
    return (
      <div className={s.empty}>
        {emptyText ?? (en ? 'No eligible study sessions in this period.' : '这一时段还没有有效专注记录。')}
      </div>
    )
  }

  const size = compact ? 156 : 196
  const cx = size / 2
  const cy = size / 2
  const outerR = compact ? 66 : 84
  const innerR = compact ? 42 : 53

  return (
    <div className={s.wrap} data-compact={compact || undefined}>
      <div className={s.chartBox}>
        <svg
          width={size}
          height={size}
          viewBox={`0 0 ${size} ${size}`}
          className={s.svg}
          role="img"
          aria-label={ariaLabel ?? (en ? 'Study duration distribution pie chart' : '专注时长分布饼图')}
        >
          {arcs.map(arc => {
            const isActive = activeId === arc.id
            const dimmed = activeId !== null && !isActive
            if (arc.isFullCircle) {
              return (
                <circle
                  key={arc.id}
                  cx={cx}
                  cy={cy}
                  r={(outerR + innerR) / 2}
                  fill="none"
                  stroke={arc.color}
                  strokeWidth={outerR - innerR}
                  className={s.slice}
                  data-active={isActive || undefined}
                  data-dimmed={dimmed || undefined}
                  onMouseEnter={() => setHoveredId(arc.id)}
                  onMouseLeave={() => setHoveredId(null)}
                  onClick={() => setLockedId(prev => (prev === arc.id ? null : arc.id))}
                />
              )
            }
            return (
              <path
                key={arc.id}
                d={donutArcPath(cx, cy, outerR, innerR, arc.startDeg, arc.endDeg)}
                fill={arc.color}
                className={s.slice}
                data-active={isActive || undefined}
                data-dimmed={dimmed || undefined}
                style={{ transformOrigin: `${cx}px ${cy}px` }}
                onMouseEnter={() => setHoveredId(arc.id)}
                onMouseLeave={() => setHoveredId(null)}
                onClick={() => setLockedId(prev => (prev === arc.id ? null : arc.id))}
              />
            )
          })}
        </svg>

        <div className={s.centerReadout} aria-hidden="true">
          <strong className={s.centerValue}>
            {activeItem ? `${activeItem.percent.toFixed(1)}%` : formatFocusMinutes(effectiveTotal)}
          </strong>
          <span className={s.centerLabel} title={activeItem ? activeItem.label : undefined}>
            {activeItem ? activeItem.label : (en ? 'Total focus' : '累计专注')}
          </span>
        </div>
      </div>

      <ul className={s.legend}>
        {arcs.map(arc => {
          const isActive = activeId === arc.id
          return (
            <li key={arc.id}>
              <button
                type="button"
                className={s.legendBtn}
                data-active={isActive || undefined}
                aria-pressed={lockedId === arc.id}
                onMouseEnter={() => setHoveredId(arc.id)}
                onMouseLeave={() => setHoveredId(null)}
                onFocus={() => setHoveredId(arc.id)}
                onBlur={() => setHoveredId(null)}
                onClick={() => setLockedId(prev => (prev === arc.id ? null : arc.id))}
              >
                <span className={s.dot} style={{ background: arc.color }} aria-hidden="true" />
                <span className={s.legendTitle} title={arc.label}>{arc.label}</span>
                <span className={s.legendMetrics}>
                  <b>{formatFocusMinutes(arc.minutes)}</b>
                  <small>{arc.percent.toFixed(1)}%</small>
                </span>
              </button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
