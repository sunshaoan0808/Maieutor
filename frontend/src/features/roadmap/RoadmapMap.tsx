import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Check,
  CircleHelp,
  ClipboardCheck,
  Compass,
  Flag,
  Focus,
  LockKeyhole,
} from 'lucide-react'
import type { RoadmapStage, RoadmapStatus } from '../../services/learningRoadmapApi'
import { prefersReducedMotion, useFocusPulse } from '../../ui/motion'
import {
  connectedMapNodes,
  extractNodeDimensions,
  layoutRoadmap,
  pathBetween,
  prerequisitePathBetween,
  type NodeDimensionSlot,
} from './roadmapMapModel'
import s from './roadmapMap.module.css'

const DIMS_STORAGE_PREFIX = 'mx-roadmap-dims:'

function readProvenDimsSnapshot(scopeKey: string): Record<string, string[]> {
  try {
    const raw = sessionStorage.getItem(DIMS_STORAGE_PREFIX + scopeKey)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as unknown
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, string[]>) : {}
  } catch {
    return {}
  }
}

function writeProvenDimsSnapshot(scopeKey: string, snapshot: Record<string, string[]>): void {
  try {
    sessionStorage.setItem(DIMS_STORAGE_PREFIX + scopeKey, JSON.stringify(snapshot))
  } catch {
    /* private mode */
  }
}

const COMPACT_MEDIA_QUERY = '(max-width: 700px)'
const ROMAN = ['Ⅰ', 'Ⅱ', 'Ⅲ', 'Ⅳ', 'Ⅴ', 'Ⅵ', 'Ⅶ', 'Ⅷ', 'Ⅸ', 'Ⅹ']
const icons: Record<RoadmapStatus, typeof Compass> = {
  mastered: Check,
  needs_validation: ClipboardCheck,
  learning: Compass,
  not_started: LockKeyhole,
  needs_diagnosis: CircleHelp,
}

function useCompactMap(): boolean {
  const [compact, setCompact] = useState(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
    return window.matchMedia(COMPACT_MEDIA_QUERY).matches
  })

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const mql = window.matchMedia(COMPACT_MEDIA_QUERY)
    setCompact(mql.matches)
    const onChange = (event: MediaQueryListEvent) => setCompact(event.matches)
    if (typeof mql.addEventListener === 'function') {
      mql.addEventListener('change', onChange)
      return () => mql.removeEventListener('change', onChange)
    }
    mql.addListener?.(onChange)
    return () => mql.removeListener?.(onChange)
  }, [])

  return compact
}

function dimensionArcPaths(slots: NodeDimensionSlot[], cx: number, cy: number, r: number) {
  const count = Math.max(1, slots.length)
  const step = 360 / count
  const gap = 12
  return slots.map((slot, i) => {
    const a1 = ((i * step - 90 + gap / 2) * Math.PI) / 180
    const a2 = (((i + 1) * step - 90 - gap / 2) * Math.PI) / 180
    const x1 = cx + Math.cos(a1) * r
    const y1 = cy + Math.sin(a1) * r
    const x2 = cx + Math.cos(a2) * r
    const y2 = cy + Math.sin(a2) * r
    return {
      key: slot.key,
      label: slot.label,
      proven: slot.proven,
      d: `M ${x1.toFixed(1)} ${y1.toFixed(1)} A ${r} ${r} 0 0 1 ${x2.toFixed(1)} ${y2.toFixed(1)}`,
    }
  })
}

const FILE_EXT_RE = /\.(?:pdf|docx|pptx|epub|md|markdown|html|htm|txt)$/i

function cleanNodeLabel(raw: string): string {
  const text = (raw || '').trim()
  if (!FILE_EXT_RE.test(text)) return text
  const leaf = text.split(' / ').pop()?.trim() || text
  return leaf.replace(FILE_EXT_RE, '').trim() || leaf
}

function progressSummary(masteredNodes: number, totalNodes: number): { label: string; tone: 'start' | 'mid' | 'done' } {
  if (totalNodes > 0 && masteredNodes >= totalNodes) return { label: '全部已掌握', tone: 'done' }
  if (masteredNodes > 0) return { label: '学习进行中', tone: 'mid' }
  return { label: '待开始', tone: 'start' }
}

export function RoadmapMap({
  stages,
  selectedKey,
  currentKey,
  scopeKey = 'default',
  onSelect,
}: {
  stages: RoadmapStage[]
  selectedKey: string | null
  currentKey: string | null
  scopeKey?: string
  onSelect: (nodeKey: string, stageKey: string) => void
}) {
  const compact = useCompactMap()
  const layout = useMemo(() => layoutRoadmap(stages, { compact }), [stages, compact])
  const byKey = useMemo(() => new Map(layout.points.map(point => [point.key, point])), [layout])
  const related = useMemo(() => connectedMapNodes(layout, selectedKey), [layout, selectedKey])
  const hasPrereqFocus = related.size > 1
  const viewport = useRef<HTMLDivElement>(null)
  const nodeRefs = useRef<Map<string, HTMLButtonElement>>(new Map())
  const initializedSig = useRef<string | null>(null)
  const focusPulse = useFocusPulse()
  const [freshArcs, setFreshArcs] = useState<Set<string>>(() => new Set())

  const nodeKey = currentKey && byKey.has(currentKey) ? currentKey : layout.points[0]?.key ?? null
  const activeIndex = layout.points.findIndex(point => point.key === (selectedKey ?? nodeKey))

  useEffect(() => {
    if (!layout.points.length) return
    const prev = readProvenDimsSnapshot(scopeKey)
    const next: Record<string, string[]> = { ...prev }
    const newlyProven = new Set<string>()
    for (const point of layout.points) {
      const provenKeys = extractNodeDimensions(point.node)
        .filter(d => d.proven)
        .map(d => d.key)
      const hadSnapshot = Object.prototype.hasOwnProperty.call(prev, point.key)
      const prevSet = new Set(prev[point.key] ?? [])
      if (hadSnapshot) {
        for (const dimKey of provenKeys) {
          if (!prevSet.has(dimKey)) newlyProven.add(`${point.key}:${dimKey}`)
        }
      }
      next[point.key] = Array.from(new Set([...prevSet, ...provenKeys]))
    }
    writeProvenDimsSnapshot(scopeKey, next)
    if (newlyProven.size > 0 && !prefersReducedMotion()) {
      setFreshArcs(newlyProven)
    } else if (freshArcs.size > 0) {
      setFreshArcs(new Set())
    }
  }, [layout.points, scopeKey])

  const stats = useMemo(() => {
    const totalNodes = layout.points.length
    const masteredNodes = layout.points.filter(p => p.node.status === 'mastered').length
    const clearedStages = layout.bands.filter(b => b.territory === 'mastered').length
    const pct = totalNodes > 0 ? Math.round((masteredNodes / totalNodes) * 100) : 0
    return {
      totalNodes,
      masteredNodes,
      remainingNodes: Math.max(0, totalNodes - masteredNodes),
      clearedStages,
      totalStages: layout.bands.length,
      pct,
      status: progressSummary(masteredNodes, totalNodes),
    }
  }, [layout])

  const targetScrollTopFor = useCallback(
    (key: string | null) => {
      const point = key ? byKey.get(key) : undefined
      const el = viewport.current
      if (!point || !el) return null
      const anchorOffset = compact
        ? Math.max(132, el.clientHeight * 0.36)
        : Math.max(160, el.clientHeight * 0.38)
      return Math.max(0, point.y - anchorOffset)
    },
    [byKey, compact],
  )

  const scrollToNode = useCallback(
    (key: string | null, smooth = true) => {
      const targetTop = targetScrollTopFor(key)
      const el = viewport.current
      if (targetTop === null || !el) return
      const behavior: ScrollBehavior = smooth && !prefersReducedMotion() ? 'smooth' : 'auto'
      if (typeof el.scrollTo === 'function') {
        el.scrollTo({ top: targetTop, behavior })
      } else {
        el.scrollTop = targetTop
      }
    },
    [targetScrollTopFor],
  )

  const locateCurrent = useCallback(() => {
    if (!nodeKey) return
    const point = byKey.get(nodeKey)
    const el = viewport.current
    const targetTop = targetScrollTopFor(nodeKey)
    const alreadyCentered = el != null && targetTop !== null
      && Math.abs(el.scrollTop - targetTop) <= Math.max(72, el.clientHeight * 0.16)

    if (alreadyCentered && selectedKey !== nodeKey && point) {
      // Stage 2: already in viewport center -> synchronize right detail pane.
      onSelect(point.key, point.stage.key)
    } else {
      // Stage 1: scroll viewport to focus node without clobbering right detail pane.
      scrollToNode(nodeKey, true)
    }
    focusPulse(nodeRefs.current.get(nodeKey) ?? null)
  }, [byKey, focusPulse, nodeKey, onSelect, scrollToNode, selectedKey, targetScrollTopFor])

  useEffect(() => {
    const sig = stages.map(stage => stage.key).join('|') + ':' + layout.points.length
    if (initializedSig.current === sig) return
    initializedSig.current = sig
    scrollToNode(nodeKey, false)
  }, [stages, layout.points.length, nodeKey, scrollToNode])

  const navigateIndex = (offset: number) => {
    if (!layout.points.length) return
    const index = Math.max(0, Math.min(layout.points.length - 1, (activeIndex < 0 ? 0 : activeIndex) + offset))
    const next = layout.points[index]
    onSelect(next.key, next.stage.key)
    scrollToNode(next.key)
  }

  const keyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest('button')) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowRight') {
      event.preventDefault()
      navigateIndex(1)
    } else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') {
      event.preventDefault()
      navigateIndex(-1)
    } else if (event.key === 'Home') {
      event.preventDefault()
      scrollToNode(nodeKey)
    }
  }

  if (!layout.points.length) return <div className={s.empty}>还没有知识节点，请先导入或确认一条路线。</div>

  return (
    <section className={s.shell} aria-label="学习路线图">
      {/* Single slim progress ribbon: verification state + progress bar + stage jump pills + locate button */}
      <header className={s.slimRibbon} aria-label="路线进度与阶段导航">
        <div className={s.progressCluster}>
          <span className={s.journeyRankBadge} data-tone={stats.status.tone}>
            {stats.status.tone === 'done' && <Check size={12} aria-hidden="true" />}
            {stats.status.label}
          </span>
          <div
            className={s.journeyTrack}
            role="progressbar"
            aria-valuenow={stats.pct}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label="路线总完成度"
            title={`已完成 ${stats.clearedStages}/${stats.totalStages} 阶段 · 已掌握 ${stats.masteredNodes}/${stats.totalNodes}`}
          >
            <span className={s.journeyFill} style={{ width: `${Math.max(stats.pct, stats.masteredNodes > 0 ? 4 : 0)}%` }} />
          </div>
          <strong className={s.journeyPct}>{stats.masteredNodes}/{stats.totalNodes}</strong>
        </div>

        <div className={s.ribbonRight}>
          {layout.bands.length > 1 && (
            <nav className={s.stagePillsInline} aria-label="阶段快速跳转">
              {layout.bands.map((band, i) => {
                const hasActive = stages[band.index]?.nodes.some(n => n.key === (selectedKey ?? nodeKey))
                return (
                  <button
                    key={band.key}
                    type="button"
                    className={s.stageJumpPill}
                    data-territory={band.territory}
                    data-active={hasActive || undefined}
                    title={`第 ${i + 1} 阶段 · ${band.title}`}
                    onClick={() => {
                      onSelect(band.firstNodeKey, band.key)
                      scrollToNode(band.firstNodeKey)
                    }}
                  >
                    <span className={s.stageRoman}>{ROMAN[i] ?? `S${i + 1}`}</span>
                    <span className={s.stageJumpStat}>
                      {band.territory === 'mastered' ? '✓' : `${band.masteredCount}/${band.count}`}
                    </span>
                  </button>
                )
              })}
            </nav>
          )}
          <button
            type="button"
            className={s.locateIconBtn}
            title={selectedKey && nodeKey && selectedKey !== nodeKey ? '定位当前重点节点（已居中时再点同步详情）' : '定位到当前重点节点'}
            aria-label="定位当前节点"
            onClick={locateCurrent}
          >
            <Focus size={14} aria-hidden="true" />
          </button>
        </div>
      </header>

      {/* Fixed-scale vertical scroll viewport (no horizontal panning or zooming) */}
      <div
        ref={viewport}
        className={s.viewport}
        role="region"
        tabIndex={0}
        aria-label="学习路径地图，滚轮上下滑动浏览，方向键切换节点"
        onKeyDown={keyDown}
      >
        <div className={s.world} data-compact={compact || undefined} style={{ height: layout.height }}>
          {/* Organic topographic contour layer */}
          <svg
            className={s.terrain}
            viewBox={`0 0 ${layout.width} ${layout.height}`}
            preserveAspectRatio="none"
            aria-hidden="true"
          >
            <defs>
              <radialGradient id="mx-atlas-sage" cx="50%" cy="50%" r="55%">
                <stop offset="0%" stopColor="var(--mx-m3)" stopOpacity="0.13" />
                <stop offset="100%" stopColor="var(--mx-m3)" stopOpacity="0" />
              </radialGradient>
              <radialGradient id="mx-atlas-live" cx="50%" cy="50%" r="55%">
                <stop offset="0%" stopColor="var(--mx-live)" stopOpacity="0.07" />
                <stop offset="100%" stopColor="var(--mx-live)" stopOpacity="0" />
              </radialGradient>
              <radialGradient id="mx-atlas-fog" cx="50%" cy="50%" r="55%">
                <stop offset="0%" stopColor="var(--mx-sunken)" stopOpacity="0.28" />
                <stop offset="100%" stopColor="var(--mx-sunken)" stopOpacity="0.04" />
              </radialGradient>
            </defs>
            {layout.bands.map(band => {
              const containsCurrent = nodeKey ? stages[band.index]?.nodes.some(n => n.key === nodeKey) : false
              const territory = containsCurrent && band.territory === 'fog' ? 'active' : band.territory
              const washUrl =
                territory === 'mastered'
                  ? 'url(#mx-atlas-sage)'
                  : territory === 'active'
                    ? 'url(#mx-atlas-live)'
                    : 'url(#mx-atlas-fog)'
              return (
                <g key={band.key} className={s.contourGroup} data-territory={territory}>
                  <ellipse
                    cx={layout.width / 2}
                    cy={band.y + band.height / 2}
                    rx={layout.width * 0.44}
                    ry={band.height * 0.48}
                    fill={washUrl}
                  />
                  <path d={band.outerContour} className={s.contourOuter} />
                  <path d={band.innerContour} className={s.contourInner} />
                </g>
              )
            })}
          </svg>

          {/* Stage headers with academic progress status */}
          {layout.bands.map((band, i) => {
            const containsCurrent = nodeKey ? stages[band.index]?.nodes.some(n => n.key === nodeKey) : false
            const territory = containsCurrent && band.territory === 'fog' ? 'active' : band.territory
            const stagePct = Math.round((band.masteredCount / Math.max(1, band.count)) * 100)
            return (
              <div
                key={band.key}
                className={s.island}
                data-territory={territory}
                style={{ top: band.y, height: band.height }}
              >
                <div className={s.islandHead}>
                  <span className={s.islandTitle}>
                    <span className={s.islandIndex}>{ROMAN[i] ?? `S${i + 1}`}</span>
                    <span>第 {i + 1} 阶段 · {cleanNodeLabel(band.title)}</span>
                  </span>
                  {territory === 'mastered' ? (
                    <span className={s.stageClearedSeal}>
                      <Check size={12} aria-hidden="true" />
                      {`已掌握 ${band.masteredCount}/${band.count} · 本阶段已完成`}
                    </span>
                  ) : territory === 'active' ? (
                    <span className={s.islandBadge} data-territory="active">
                      {`已掌握 ${band.masteredCount}/${band.count} · 进行中`}
                    </span>
                  ) : (
                    <span className={s.islandBadge} data-territory="fog">
                      {`待开始 · ${band.count} 个知识点`}
                    </span>
                  )}
                </div>
                <div className={s.stageMiniTrack} aria-hidden="true">
                  <span
                    className={s.stageMiniFill}
                    data-territory={territory}
                    style={{ width: `${stagePct}%` }}
                  />
                </div>
              </div>
            )
          })}

          {/* Glowing lit trails & prerequisite arcs */}
          <svg
            className={s.links}
            viewBox={`0 0 ${layout.width} ${layout.height}`}
            preserveAspectRatio="none"
            aria-hidden="true"
          >
            <defs>
              <marker id="map-prerequisite-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3.5" orient="auto">
                <path d="M0 0.5 L6.5 3.5 L0 6.5" fill="none" stroke="var(--mx-evidence)" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
            </defs>
            {layout.edges.map(edge => {
              const start = byKey.get(edge.from)
              const end = byKey.get(edge.to)
              if (!start || !end) return null
              const highlight = selectedKey && (edge.from === selectedKey || edge.to === selectedKey)
              const dimmed = hasPrereqFocus && !highlight
              const d = edge.type === 'prerequisite' ? prerequisitePathBetween(start, end) : pathBetween(start, end)
              const trailState =
                edge.type !== 'sequence'
                  ? undefined
                  : start.node.status === 'mastered' && end.node.status === 'mastered'
                    ? 'lit'
                    : end.key === nodeKey || start.key === nodeKey
                      ? 'active'
                      : 'future'
              return (
                <path
                  key={`${edge.type}:${edge.from}:${edge.to}`}
                  d={d}
                  className={edge.type === 'sequence' ? s.sequence : s.prerequisite}
                  data-trail={trailState}
                  data-highlighted={highlight || undefined}
                  data-dimmed={dimmed || undefined}
                  markerEnd={edge.type === 'prerequisite' ? 'url(#map-prerequisite-arrow)' : undefined}
                />
              )
            })}
          </svg>

          {/* Fixed-size crisp waypoint cards */}
          {layout.points.map(point => {
            const node = point.node
            const Icon = icons[node.status] ?? CircleHelp
            const active = selectedKey === node.key
            const isCurrent = node.key === nodeKey
            const relatedNode = related.has(node.key)
            const dimmed = hasPrereqFocus && !relatedNode
            const orderLabel = String(point.globalIndex + 1).padStart(2, '0')
            const dims = extractNodeDimensions(node)
            const provenDims = dims.filter(d => d.proven).length
            const arcs = dimensionArcPaths(dims, 24, 24, 20)
            const leftPct = (point.x / layout.width) * 100

            return (
              <button
                key={node.key}
                ref={el => {
                  if (el) nodeRefs.current.set(node.key, el)
                  else nodeRefs.current.delete(node.key)
                }}
                type="button"
                className={s.node}
                data-status={node.status}
                data-current={isCurrent || undefined}
                data-selected={active || undefined}
                data-related={relatedNode || undefined}
                data-dimmed={dimmed || undefined}
                data-due={node.review_due || undefined}
                data-blocked={node.blocked || undefined}
                style={{ left: `${leftPct.toFixed(2)}%`, top: point.y - 40 }}
                aria-pressed={active}
                aria-label={
                  '第 ' +
                  (point.globalIndex + 1) +
                  ' 节点，' +
                  node.title +
                  '，' +
                  node.status_label +
                  (node.review_due ? '，需要复习' : '')
                }
                onClick={() => onSelect(node.key, point.stage.key)}
              >
                <span className={s.starBadge} aria-hidden="true">
                  <svg viewBox="0 0 48 48" className={s.starRingSvg}>
                    {isCurrent && (
                      <circle cx="24" cy="24" r="19" className={s.beaconPulse} />
                    )}
                    {node.review_due && (
                      <circle cx="24" cy="24" r="22.5" className={s.dueHalo} />
                    )}
                    {arcs.map(arc => {
                      const isFresh = arc.proven && freshArcs.has(`${node.key}:${arc.key}`)
                      return (
                        <path
                          key={arc.key}
                          d={arc.d}
                          pathLength={isFresh ? 1 : undefined}
                          data-fresh-proven={isFresh ? 'true' : undefined}
                          className={arc.proven ? s.dimArcProven : s.dimArcEmpty}
                        />
                      )
                    })}
                  </svg>
                  <span className={s.orb}>
                    <Icon size={15} strokeWidth={2.2} />
                  </span>
                </span>
                <span className={s.nodeBody}>
                  <span className={s.nodeMeta}>
                    <span className={s.nodeIndex}>{orderLabel}</span>
                    <span className={s.nodeStatusText}>
                      {isCurrent && node.status !== 'mastered'
                        ? '当前重点'
                        : node.status === 'needs_validation'
                          ? '待自测'
                          : node.status === 'needs_diagnosis'
                            ? '未测'
                            : node.status_label}
                      {node.review_due ? ' · 该复习了' : ''}
                    </span>
                  </span>
                  <strong className={s.nodeTitle}>{cleanNodeLabel(node.title)}</strong>
                  <span className={s.nodeFootRow}>
                    {provenDims > 0 ? (
                      <span className={s.nodeEvidenceLine}>掌握度 {provenDims}/{dims.length}</span>
                    ) : (
                      <span className={s.nodeWaitingLine}>还没测过</span>
                    )}
                    {node.status === 'mastered' && (
                      <span className={s.masteredStamp} title="需通过独立自测">已掌握</span>
                    )}
                  </span>
                </span>
              </button>
            )
          })}
        </div>

        {/* Route progress summary at the end of the trail */}
        <div className={s.summitCard} data-done={stats.remainingNodes === 0 || undefined}>
          <span className={s.summitIcon} aria-hidden="true">
            {stats.remainingNodes === 0 ? <Check size={16} /> : <Flag size={16} />}
          </span>
          <div className={s.summitCopy}>
            <strong>
              {stats.remainingNodes === 0
                ? '本路线全部知识节点已掌握（自测通过）'
                : `已掌握 ${stats.masteredNodes} / ${stats.totalNodes} 个，还剩 ${stats.remainingNodes} 个待学`}
            </strong>
            <span>
              {stats.remainingNodes === 0
                ? '可以去知识星图串一串关联，或切到下一个学习目标。'
                : '做完自测后，这里的进度环和路线会自动更新。'}
            </span>
          </div>
        </div>
      </div>

      {/* Minimal footer legend */}
      <footer className={s.legendBar} aria-label="地图连线说明">
        <span><i className={s.legendLit} />已学完</span>
        <span><i className={s.legendRoute} />建议顺序</span>
        <span><i className={s.legendPrerequisite} />前置知识</span>
        <span><i className={s.legendArc} />掌握进度环</span>
      </footer>
    </section>
  )
}
