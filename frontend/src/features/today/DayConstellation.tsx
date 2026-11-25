import { useEffect, useMemo, useState, type CSSProperties } from 'react'
import { Tooltip, TooltipProvider } from '../../ui'
import { Odometer, type Phase } from '../../ui/ConceptProgress'
import { tr, trf } from '../../i18n'
import type { DayProgress } from '../../services/dailyFeedbackApi'
import s from './dayConstellation.module.css'

/*
 * F10 hero: today's lit concepts appear star by star, chapters join into
 * constellations, then the count rolls up and a few amber leaves drift away.
 * Plays once per local day; afterwards it renders the finished sky.
 */

type Lit = NonNullable<DayProgress['concepts_lit']>
interface Star { id: number; name: string; isNew: boolean; x: number; y: number; cluster: number; order: number }
interface Cluster { title: string; count: number; x: number; extra: number }

const W = 520
const H = 172
const MAX_CLUSTERS = 4
const MAX_STARS = 12
const STAR_STEP = 95
const PLAYED_PREFIX = 'mx-day-constellation:'

function hash(n: number): number {
  const x = Math.sin(n * 12.9898) * 43758.5453
  return x - Math.floor(x)
}

/** Deterministic phyllotaxis per chapter, so the same day draws the same sky. */
export function layoutConstellation(lit: Lit): { stars: Star[]; clusters: Cluster[]; lines: Array<[Star, Star]> } {
  const groups = lit.slice(0, MAX_CLUSTERS)
  const hidden = lit.slice(MAX_CLUSTERS).reduce((sum, group) => sum + group.concepts.length, 0)
  const width = W / Math.max(1, groups.length)
  const stars: Star[] = []
  const clusters: Cluster[] = []
  const lines: Array<[Star, Star]> = []
  let order = 0
  groups.forEach((group, ci) => {
    const cx = width * (ci + 0.5)
    const cy = H / 2 - 14
    const concepts = group.concepts.slice(0, MAX_STARS)
    const spread = Math.min(width * 0.36, 92) / Math.sqrt(concepts.length + 0.5)
    const placed: Star[] = []
    concepts.forEach((concept, k) => {
      const angle = k * 2.39996 + hash(concept.id) * 0.6
      const radius = spread * Math.sqrt(k + 0.6)
      const star: Star = {
        id: concept.id, name: concept.name, isNew: concept.new, cluster: ci, order: order++,
        x: cx + Math.cos(angle) * radius * 1.15,
        y: cy + Math.sin(angle) * radius * 0.78,
      }
      if (placed.length) {
        const nearest = placed.reduce((best, other) =>
          Math.hypot(other.x - star.x, other.y - star.y) < Math.hypot(best.x - star.x, best.y - star.y) ? other : best)
        lines.push([nearest, star])
      }
      placed.push(star)
      stars.push(star)
    })
    clusters.push({
      title: group.chapter_title, count: group.concepts.length, x: cx,
      extra: ci === groups.length - 1 ? hidden : 0,
    })
  })
  return { stars, clusters, lines }
}

const LEAVES = Array.from({ length: 8 }, (_, i) => {
  const angle = (-152 + (i * 124) / 7) * (Math.PI / 180)
  const distance = 74 + (i % 3) * 18
  return { dx: Math.cos(angle) * distance, dy: Math.sin(angle) * distance, rot: 90 + i * 37 }
})

export function DayConstellation({ progress }: { progress: DayProgress }) {
  const lit = useMemo(() => progress.concepts_lit ?? [], [progress.concepts_lit])
  const sky = useMemo(() => layoutConstellation(lit), [lit])
  const total = lit.reduce((sum, group) => sum + group.concepts.length, 0)
  const fresh = lit.reduce((sum, group) => sum + group.concepts.filter(c => c.new).length, 0)
  const key = PLAYED_PREFIX + progress.day
  const [phase, setPhase] = useState<Phase>(() => {
    try { return localStorage.getItem(key) ? 'done' : 'before' } catch { return 'done' }
  })
  const [hot, setHot] = useState<number | null>(null)
  const starsEnd = 200 + Math.max(0, sky.stars.length - 1) * STAR_STEP + 420
  useEffect(() => {
    if (phase !== 'before') return
    const frame = requestAnimationFrame(() => {
      try { localStorage.setItem(key, '1') } catch { /* private mode */ }
      setPhase('play')
    })
    return () => cancelAnimationFrame(frame)
  }, [phase, key])
  useEffect(() => {
    if (phase !== 'play') return
    const timer = window.setTimeout(() => setPhase('done'), starsEnd + 1600)
    return () => window.clearTimeout(timer)
  }, [phase, starsEnd])
  if (!total) return null
  const style = {
    '--lines-at': `${Math.min(starsEnd - 200, 1000)}ms`,
    '--count-at': `${Math.min(starsEnd, 1500)}ms`,
    '--leaves-at': `${Math.min(starsEnd, 1500) + 380}ms`,
  } as CSSProperties
  return <TooltipProvider><div className={s.root} data-phase={phase} style={style}
    data-hot={hot == null ? undefined : 'true'}>
    <svg className={s.sky} viewBox={`0 0 ${W} ${H}`} role="img"
      aria-label={trf('今天点亮了 {0} 个知识点', [total])}>
      <defs>
        <radialGradient id="mxStarGlow">
          <stop offset="0%" stopColor="var(--mx-m3)" stopOpacity="0.75" />
          <stop offset="100%" stopColor="var(--mx-m3)" stopOpacity="0" />
        </radialGradient>
      </defs>
      {sky.lines.map(([a, b], i) => <line key={`${a.id}-${b.id}`} className={s.line}
        data-cluster={a.cluster} data-dim={String(hot != null && hot !== a.cluster)}
        x1={a.x} y1={a.y} x2={b.x} y2={b.y} pathLength={1}
        style={{ '--i': i } as CSSProperties} />)}
      {sky.stars.map(star => <Tooltip key={star.id} label={<span className={s.tip}>
        <strong>{star.name}</strong><span>{star.isNew ? tr('第一次练到') : tr('今天又练了一遍')}</span>
      </span>}>
        <g className={s.star} data-new={String(star.isNew)} tabIndex={0}
          data-dim={String(hot != null && hot !== star.cluster)}
          style={{ '--d': `${200 + star.order * STAR_STEP}ms`, transformOrigin: `${star.x}px ${star.y}px` } as CSSProperties}
          onMouseEnter={() => setHot(star.cluster)} onMouseLeave={() => setHot(null)}
          onFocus={() => setHot(star.cluster)} onBlur={() => setHot(null)} aria-label={star.name}>
          {star.isNew && <circle className={s.halo} cx={star.x} cy={star.y} r={17} fill="url(#mxStarGlow)" />}
          <circle className={s.core} cx={star.x} cy={star.y} r={star.isNew ? 6.5 : 5} />
          <circle className={s.glint} cx={star.x - 1.8} cy={star.y - 1.8} r={star.isNew ? 1.8 : 1.3} />
        </g>
      </Tooltip>)}
      {sky.clusters.map((cluster, ci) => <text key={ci} className={s.label} x={cluster.x} y={H - 8}
        textAnchor="middle" data-dim={String(hot != null && hot !== ci)}
        style={{ '--i': ci } as CSSProperties}
        onMouseEnter={() => setHot(ci)} onMouseLeave={() => setHot(null)}>
        {truncate(cluster.title, 12)} · {cluster.count}{cluster.extra ? ` · +${cluster.extra}` : ''}
      </text>)}
    </svg>
    <div className={s.headline}>
      <span className={s.leaves} aria-hidden>
        {phase === 'play' && LEAVES.map((leaf, i) => <i key={i} style={{
          '--dx': `${leaf.dx}px`, '--dy': `${leaf.dy}px`, '--rot': `${leaf.rot}deg`, '--j': i,
        } as CSSProperties} />)}
      </span>
      {tr('今天点亮了')}{' '}
      <strong><Odometer from={0} to={total} phase={phase} delay={Math.min(starsEnd, 1500)} /></strong>
      {' '}{tr('个知识点')}
    </div>
    {fresh > 0 && <p className={s.sub}>{trf('其中 {0} 个是第一次练到', [fresh])}</p>}
  </div></TooltipProvider>
}

function truncate(text: string, max: number): string {
  return [...text].length > max ? [...text].slice(0, max - 1).join('') + '…' : text
}
