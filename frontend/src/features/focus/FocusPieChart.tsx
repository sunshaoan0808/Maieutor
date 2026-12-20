import { useId, useMemo, useState } from 'react'
import { formatFocusMinutes } from './focusStatsModel'
import type { FocusPieSlice } from './focusTodoSets'
import s from './focusPieChart.module.css'

const PALETTE = [
  'var(--fp-c0)',
  'var(--fp-c1)',
  'var(--fp-c2)',
  'var(--fp-c3)',
  'var(--fp-c4)',
  'var(--fp-c5)',
  'var(--fp-c6)',
  'var(--fp-c7)',
] as const

/** Map legacy stored swatch literals to theme-aware mineral palette variables. */
const SWATCH_TO_TOKEN: Record<string, string> = {
  '#B8503E': 'var(--fp-c0)',
  '#3F7B64': 'var(--fp-c1)',
  '#3D6288': 'var(--fp-c2)',
  '#BA8234': 'var(--fp-c3)',
  '#795B8D': 'var(--fp-c4)',
  '#3F7B84': 'var(--fp-c5)',
  '#906A4E': 'var(--fp-c6)',
  'oklch(0.525 0.175 27)': 'var(--fp-c0)',
  'oklch(0.52 0.09 164)': 'var(--fp-c1)',
  'oklch(0.43 0.105 258)': 'var(--fp-c2)',
  'oklch(0.56 0.14 55)': 'var(--fp-c3)',
  'oklch(0.55 0.1 300)': 'var(--fp-c4)',
  'oklch(0.6 0.08 220)': 'var(--fp-c5)',
  'oklch(0.64 0.14 85)': 'var(--fp-c6)',
}

function resolveSliceColor(id: string, rawColor: string | undefined, idx: number): string {
  if (id === OTHER_ID) return OTHER_COLOR
  const trimmed = rawColor?.trim() ?? ''
  if (!trimmed) return PALETTE[idx % PALETTE.length]
  return SWATCH_TO_TOKEN[trimmed] ?? trimmed
}

const OTHER_ID = '__other__'
const OTHER_COLOR = 'var(--fp-other)'

const DIAL_TICK_COUNT = 24

function polarToCartesian(cx: number, cy: number, r: number, angleDeg: number) {
  const rad = ((angleDeg - 90) * Math.PI) / 180
  return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) }
}

function rawDonutArcPath(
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

/**
 * Annular sector with G1-continuous tangent corner fillets.
 * Safely clamps corner radii on thin slivers so adjacent arcs never collide.
 */
function roundedDonutArcPath(
  cx: number,
  cy: number,
  outerR: number,
  innerR: number,
  startDeg: number,
  endDeg: number,
  cornerR = 3.5,
): string {
  const sweep = Math.max(0.5, endDeg - startDeg)
  const ringW = outerR - innerR
  const maxR = Math.min(cornerR, ringW * 0.42)
  const sweepRad = (sweep * Math.PI) / 180

  const rOut = Math.min(maxR, (sweepRad * outerR) * 0.4)
  const rIn = Math.min(maxR, (sweepRad * innerR) * 0.4)

  if (rOut < 0.7 || rIn < 0.5) {
    return rawDonutArcPath(cx, cy, outerR, innerR, startDeg, endDeg)
  }

  const dAngOut = (Math.asin(Math.min(0.95, rOut / (outerR - rOut))) * 180) / Math.PI
  const dAngIn = (Math.asin(Math.min(0.95, rIn / (innerR + rIn))) * 180) / Math.PI

  if (dAngOut * 2 >= sweep * 0.92 || dAngIn * 2 >= sweep * 0.92) {
    return rawDonutArcPath(cx, cy, outerR, innerR, startDeg, endDeg)
  }

  const outerRad = Math.sqrt(Math.max(0, (outerR - rOut) ** 2 - rOut ** 2))
  const innerRad = Math.sqrt(Math.max(0, (innerR + rIn) ** 2 - rIn ** 2))
  if (outerRad <= innerRad) {
    return rawDonutArcPath(cx, cy, outerR, innerR, startDeg, endDeg)
  }

  const pOuterStart = polarToCartesian(cx, cy, outerR, startDeg + dAngOut)
  const pOuterEnd = polarToCartesian(cx, cy, outerR, endDeg - dAngOut)
  const pRadEndOuter = polarToCartesian(cx, cy, outerRad, endDeg)
  const pRadEndInner = polarToCartesian(cx, cy, innerRad, endDeg)
  const pInnerEnd = polarToCartesian(cx, cy, innerR, endDeg - dAngIn)
  const pInnerStart = polarToCartesian(cx, cy, innerR, startDeg + dAngIn)
  const pRadStartInner = polarToCartesian(cx, cy, innerRad, startDeg)
  const pRadStartOuter = polarToCartesian(cx, cy, outerRad, startDeg)

  const largeOuter = endDeg - startDeg - dAngOut * 2 > 180 ? 1 : 0
  const largeInner = endDeg - startDeg - dAngIn * 2 > 180 ? 1 : 0

  return [
    `M ${pOuterStart.x.toFixed(2)} ${pOuterStart.y.toFixed(2)}`,
    `A ${outerR} ${outerR} 0 ${largeOuter} 1 ${pOuterEnd.x.toFixed(2)} ${pOuterEnd.y.toFixed(2)}`,
    `A ${rOut.toFixed(2)} ${rOut.toFixed(2)} 0 0 1 ${pRadEndOuter.x.toFixed(2)} ${pRadEndOuter.y.toFixed(2)}`,
    `L ${pRadEndInner.x.toFixed(2)} ${pRadEndInner.y.toFixed(2)}`,
    `A ${rIn.toFixed(2)} ${rIn.toFixed(2)} 0 0 1 ${pInnerEnd.x.toFixed(2)} ${pInnerEnd.y.toFixed(2)}`,
    `A ${innerR} ${innerR} 0 ${largeInner} 0 ${pInnerStart.x.toFixed(2)} ${pInnerStart.y.toFixed(2)}`,
    `A ${rIn.toFixed(2)} ${rIn.toFixed(2)} 0 0 1 ${pRadStartInner.x.toFixed(2)} ${pRadStartInner.y.toFixed(2)}`,
    `L ${pRadStartOuter.x.toFixed(2)} ${pRadStartOuter.y.toFixed(2)}`,
    `A ${rOut.toFixed(2)} ${rOut.toFixed(2)} 0 0 1 ${pOuterStart.x.toFixed(2)} ${pOuterStart.y.toFixed(2)}`,
    'Z',
  ].join(' ')
}

/**
 * Normalize slice spans so they always close cleanly to 360° with uniform gaps
 * while guaranteeing tiny slices stay visibly clickable.
 */
function distributeArcSpans(minutesList: number[], gapDeg: number): number[] {
  const n = minutesList.length
  if (n === 0) return []
  if (n === 1) return [360]
  const total = minutesList.reduce((sum, m) => sum + m, 0)
  if (total <= 0) return minutesList.map(() => (360 - n * gapDeg) / n)

  const avail = Math.max(10, 360 - n * gapDeg)
  const minSpan = Math.min(4.2, avail / (n * 2.5))
  const raw = minutesList.map(m => (m / total) * avail)

  const fixed = raw.map(v => (v < minSpan ? minSpan : 0))
  const fixedSum = fixed.reduce((a, b) => a + b, 0)
  const flexRawSum = raw.reduce((sum, v, idx) => sum + (fixed[idx] > 0 ? 0 : v), 0)
  const remaining = Math.max(0, avail - fixedSum)

  return raw.map((v, idx) => {
    if (fixed[idx] > 0) return fixed[idx]
    return flexRawSum > 0 ? (v / flexRawSum) * remaining : remaining / n
  })
}

function renderCenterDuration(minutes: number, en: boolean) {
  const value = Math.max(0, Math.round(minutes))
  const hours = Math.floor(value / 60)
  const mins = value % 60
  if (hours === 0) {
    return (
      <>
        <span>{mins}</span>
        <span className={s.centerUnit}>{en ? 'm' : '分钟'}</span>
      </>
    )
  }
  if (mins === 0) {
    return (
      <>
        <span>{hours}</span>
        <span className={s.centerUnit}>{en ? 'h' : '小时'}</span>
      </>
    )
  }
  return (
    <>
      <span>{hours}</span>
      <span className={s.centerUnit}>{en ? 'h' : '时'}</span>
      <span className={s.centerGap}>{mins}</span>
      <span className={s.centerUnit}>{en ? 'm' : '分'}</span>
    </>
  )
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
  const uid = useId().replace(/:/g, '')
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [lockedId, setLockedId] = useState<string | null>(null)

  const { slices, effectiveTotal } = useMemo(() => {
    const positive = items.filter(i => i.minutes > 0)
    const sliceSum = positive.reduce((sum, item) => sum + item.minutes, 0)
    const total = totalMinutes > sliceSum + 0.5 ? totalMinutes : sliceSum
    if (positive.length === 0 || total <= 0) {
      return { slices: [] as FocusPieSlice[], effectiveTotal: 0 }
    }

    const normalized = positive.map(item => ({
      ...item,
      percent: total > 0 ? (item.minutes / total) * 100 : 0,
    }))

    // Guard against truncated caller inputs leaving a missing gap in the ring
    const missingMinutes = total - sliceSum
    if (missingMinutes > 0.5) {
      const existingOther = normalized.find(i => i.id === OTHER_ID)
      if (existingOther) {
        existingOther.minutes += missingMinutes
        existingOther.percent = (existingOther.minutes / total) * 100
      } else {
        normalized.push({
          id: OTHER_ID,
          label: en ? 'Other' : '其他',
          minutes: missingMinutes,
          percent: (missingMinutes / total) * 100,
          count: 0,
          color: OTHER_COLOR,
        })
      }
    }

    // Keep chart legible when there are many small tasks (> 8) by folding tail into "其他"
    const maxSlices = 8
    if (normalized.length > maxSlices) {
      const head = normalized.slice(0, maxSlices - 1)
      const tail = normalized.slice(maxSlices - 1)
      const tailMinutes = tail.reduce((sum, item) => sum + item.minutes, 0)
      const tailCount = tail.reduce((sum, item) => sum + (item.count || 0), 0)
      head.push({
        id: OTHER_ID,
        label: en ? `Other (${tail.length})` : `其他（${tail.length} 项）`,
        minutes: tailMinutes,
        percent: (tailMinutes / total) * 100,
        count: tailCount,
        color: OTHER_COLOR,
      })
      return { slices: head, effectiveTotal: total }
    }

    return { slices: normalized, effectiveTotal: total }
  }, [items, totalMinutes, en])

  const activeId = hoveredId ?? (lockedId && slices.some(i => i.id === lockedId) ? lockedId : null)
  const activeItem = slices.find(i => i.id === activeId) ?? null

  const arcs = useMemo(() => {
    if (slices.length === 0 || effectiveTotal <= 0) return []
    const isSingle = slices.length === 1
    const gapDeg = isSingle ? 0 : slices.length > 6 ? 2.2 : 2.8
    const spans = distributeArcSpans(slices.map(i => i.minutes), gapDeg)
    let cursor = 0
    return slices.map((item, idx) => {
      const spanDeg = spans[idx] ?? 0
      const startDeg = cursor + gapDeg / 2
      cursor += spanDeg + gapDeg
      const color = resolveSliceColor(item.id, item.color, idx)
      return {
        ...item,
        color,
        startDeg,
        endDeg: startDeg + spanDeg,
        isFullCircle: isSingle,
      }
    })
  }, [slices, effectiveTotal])

  const size = compact ? 180 : 212
  const cx = size / 2
  const cy = size / 2
  const outerR = compact ? 71 : 85
  const innerR = compact ? 53 : 65
  const midR = (outerR + innerR) / 2
  const ringW = outerR - innerR
  const dialRimR = outerR + 9
  const innerPlateR = innerR - 4.5

  const dialTicks = useMemo(() => {
    return Array.from({ length: DIAL_TICK_COUNT }, (_, i) => {
      const deg = (i * 360) / DIAL_TICK_COUNT
      const cardinal = i % 6 === 0
      const r1 = outerR + (cardinal ? 3.5 : 4.5)
      const r2 = outerR + (cardinal ? 7.5 : 6.8)
      const p1 = polarToCartesian(cx, cy, r1, deg)
      const p2 = polarToCartesian(cx, cy, r2, deg)
      return { i, cardinal, x1: p1.x, y1: p1.y, x2: p2.x, y2: p2.y }
    })
  }, [cx, cy, outerR])

  if (slices.length === 0 || effectiveTotal <= 0) {
    return (
      <div className={s.empty}>
        {emptyText ?? (en ? 'No eligible study sessions in this period.' : '这一时段还没有有效专注记录。')}
      </div>
    )
  }

  const isSingle = arcs.length === 1
  const sheenGradId = `fp-sheen-${uid}`
  const plateGradId = `fp-plate-${uid}`

  return (
    <div
      className={s.wrap}
      data-compact={compact || undefined}
      data-single={isSingle || undefined}
    >
      <div className={s.chartBox}>
        <svg
          width={size}
          height={size}
          viewBox={`0 0 ${size} ${size}`}
          className={s.svg}
          role="img"
          aria-label={ariaLabel ?? (en ? 'Study duration distribution pie chart' : '专注时长分布饼图')}
        >
          <defs>
            <linearGradient id={sheenGradId} x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stopColor="#ffffff" stopOpacity="0.18" />
              <stop offset="48%" stopColor="#ffffff" stopOpacity="0" />
              <stop offset="100%" stopColor="#000000" stopOpacity="0.1" />
            </linearGradient>
            <radialGradient id={plateGradId} cx="50%" cy="32%" r="72%">
              <stop offset="0%" stopColor="var(--mx-raised)" />
              <stop offset="100%" stopColor="var(--mx-surface)" />
            </radialGradient>
          </defs>

          {/* Subtle horological outer bezel + 24 micro dial ticks */}
          <circle cx={cx} cy={cy} r={dialRimR} className={s.dialRim} />
          <g className={s.dialTicks} aria-hidden="true">
            {dialTicks.map(t => (
              <line
                key={t.i}
                x1={t.x1.toFixed(2)}
                y1={t.y1.toFixed(2)}
                x2={t.x2.toFixed(2)}
                y2={t.y2.toFixed(2)}
                className={t.cardinal ? s.tickCardinal : s.tickMinor}
              />
            ))}
          </g>

          {/* Recessed dial groove track */}
          <circle
            cx={cx}
            cy={cy}
            r={midR}
            fill="none"
            strokeWidth={ringW + 2}
            className={s.trackGroove}
          />

          {/* Data arcs */}
          <g>
            {arcs.map(arc => {
              const isActive = activeId === arc.id
              const dimmed = activeId !== null && !isActive
              if (arc.isFullCircle) {
                return (
                  <g
                    key={arc.id}
                    className={s.slice}
                    data-active={isActive || undefined}
                    data-dimmed={dimmed || undefined}
                    style={{ transformOrigin: `${cx}px ${cy}px` }}
                    role="button"
                    tabIndex={0}
                    aria-label={arc.label}
                    aria-pressed={lockedId === arc.id}
                    onMouseEnter={() => setHoveredId(arc.id)}
                    onMouseLeave={() => setHoveredId(null)}
                    onKeyDown={e => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault()
                        setLockedId(prev => (prev === arc.id ? null : arc.id))
                      }
                    }}
                    onClick={() => setLockedId(prev => (prev === arc.id ? null : arc.id))}
                  >
                    <circle
                      cx={cx}
                      cy={cy}
                      r={midR}
                      fill="none"
                      stroke={arc.color}
                      strokeWidth={ringW}
                    />
                    <circle
                      cx={cx}
                      cy={cy}
                      r={midR}
                      fill="none"
                      stroke={`url(#${sheenGradId})`}
                      strokeWidth={ringW}
                      pointerEvents="none"
                    />
                  </g>
                )
              }
              const d = roundedDonutArcPath(cx, cy, outerR, innerR, arc.startDeg, arc.endDeg, compact ? 3.2 : 3.8)
              return (
                <g
                  key={arc.id}
                  className={s.slice}
                  data-active={isActive || undefined}
                  data-dimmed={dimmed || undefined}
                  style={{ transformOrigin: `${cx}px ${cy}px` }}
                  role="button"
                  tabIndex={0}
                  aria-label={arc.label}
                  aria-pressed={lockedId === arc.id}
                  onMouseEnter={() => setHoveredId(arc.id)}
                  onMouseLeave={() => setHoveredId(null)}
                  onKeyDown={e => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      setLockedId(prev => (prev === arc.id ? null : arc.id))
                    }
                  }}
                  onClick={() => setLockedId(prev => (prev === arc.id ? null : arc.id))}
                >
                  <path d={d} fill={arc.color} />
                  <path d={d} fill={`url(#${sheenGradId})`} pointerEvents="none" />
                </g>
              )
            })}
          </g>

          {/* Inner raised paper watch face */}
          <circle
            cx={cx}
            cy={cy}
            r={innerPlateR}
            fill={`url(#${plateGradId})`}
            className={s.innerPlate}
            style={activeItem ? { stroke: activeItem.color, strokeOpacity: 0.45 } : undefined}
          />
        </svg>

        <div className={s.centerReadout} aria-hidden="true">
          {activeItem ? (
            <>
              <strong className={s.centerValue}>
                <span>{activeItem.percent.toFixed(1)}</span>
                <span className={s.centerUnit}>%</span>
              </strong>
              <span className={s.centerSub}>{formatFocusMinutes(activeItem.minutes)}</span>
              <span className={s.centerLabel} title={activeItem.label}>
                <i className={s.centerDot} style={{ background: activeItem.color }} />
                <span>{activeItem.label}</span>
              </span>
            </>
          ) : (
            <>
              <strong className={s.centerValue}>
                {renderCenterDuration(effectiveTotal, en)}
              </strong>
              <span className={s.centerKicker}>{en ? 'Total focus' : '累计专注'}</span>
              {!compact && (
                <span className={s.centerMeta}>
                  {en ? `${arcs.length} ${arcs.length === 1 ? 'task' : 'tasks'}` : `${arcs.length} 项任务`}
                </span>
              )}
            </>
          )}
        </div>
      </div>

      <ul className={s.legend} data-single={isSingle || undefined}>
        {arcs.map(arc => {
          const isActive = activeId === arc.id
          const barWidth = Math.max(3, Math.min(100, arc.percent))
          return (
            <li key={arc.id}>
              <button
                type="button"
                className={s.legendBtn}
                data-active={isActive || undefined}
                data-single={isSingle || undefined}
                aria-pressed={lockedId === arc.id}
                onMouseEnter={() => setHoveredId(arc.id)}
                onMouseLeave={() => setHoveredId(null)}
                onClick={() => setLockedId(prev => (prev === arc.id ? null : arc.id))}
              >
                <span className={s.legendTop}>
                  <span
                    className={s.dot}
                    style={{ background: arc.color }}
                    aria-hidden="true"
                  />
                  <span className={s.legendTitle} title={arc.label}>{arc.label}</span>
                  <span className={s.legendMetrics}>
                    <b>{formatFocusMinutes(arc.minutes)}</b>
                    <small>{arc.percent.toFixed(1)}%</small>
                  </span>
                </span>
                <span className={s.barTrack} aria-hidden="true">
                  <span
                    className={s.barFill}
                    style={{ width: `${barWidth.toFixed(1)}%`, background: arc.color }}
                  />
                </span>
                {isSingle && !compact && arc.count > 0 && (
                  <span className={s.singleFootnote}>
                    {en
                      ? `${arc.count} ${arc.count === 1 ? 'session' : 'sessions'} · 100% of this period`
                      : `共 ${arc.count} 轮专注 · 占本周期全部专注时长`}
                  </span>
                )}
              </button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
