import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { RotateCcw } from 'lucide-react'
import type { ChapterProgressSnapshot, PracticeWay } from '../services/learningApi'
import { tr, trf } from '../i18n'
import { Tooltip, TooltipProvider, cx } from './controls'
import { prefersReducedMotion } from './motion'
import { diffProgress, glowSinceLastVisit, joinNames, PRACTICE_WAYS, readSeen, staggerFor, writeSeen, type DotModel, type ProgressDiff } from './conceptProgressModel'
import s from './conceptProgress.module.css'

/*
 * "Light up the concepts": the visible change after a learning action (F6).
 * Plays once per playKey when it scrolls into view; reloads show the end state.
 */

const WAY_LABEL: Record<PracticeWay, string> = {
  explanation: '讲解', quiz: '小测', review: '复习', application: '应用',
}
const T_DOTS = 220
const T_WAYS = 420
const T_TICK = 340

export type Phase = 'before' | 'play' | 'done'
const PLAYED_KEY = 'mx-concept-progress-played'
const played = new Set<string>(readPlayed())

function readPlayed(): string[] {
  try { return JSON.parse(sessionStorage.getItem(PLAYED_KEY) || '[]') as string[] } catch { return [] }
}
function markPlayed(key: string) {
  played.add(key)
  try { sessionStorage.setItem(PLAYED_KEY, JSON.stringify([...played].slice(-200))) } catch { /* private mode */ }
}

function usePhase<T extends HTMLElement>(diff: ProgressDiff, playKey: string | number | null | undefined, total: number) {
  const key = playKey == null ? null : String(playKey)
  const initial: Phase = !diff.changed || key == null || played.has(key) || prefersReducedMotion() ? 'done' : 'before'
  const [phase, setPhase] = useState<Phase>(initial)
  const ref = useRef<T>(null)
  useEffect(() => { setPhase(initial) }, [key])
  useEffect(() => {
    if (phase !== 'before' || !ref.current) return
    const start = () => {
      if (key) markPlayed(key)
      setPhase(prefersReducedMotion() ? 'done' : 'play')
    }
    if (typeof IntersectionObserver === 'undefined') { start(); return }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { observer.disconnect(); start() }
    }, { threshold: 0.4 })
    observer.observe(ref.current)
    return () => observer.disconnect()
  }, [phase, key])
  useEffect(() => {
    if (phase !== 'play') return
    if (prefersReducedMotion()) { setPhase('done'); return }
    const timer = window.setTimeout(() => setPhase('done'), total)
    return () => window.clearTimeout(timer)
  }, [phase, total])
  const replay = () => {
    if (prefersReducedMotion()) { setPhase('done'); return }
    setPhase('before')
    requestAnimationFrame(() => requestAnimationFrame(() => setPhase('play')))
  }
  return { phase, ref, replay }
}

/** Rolling digits: the old count slides up and out, the new one settles in. */
export function Odometer({ from, to, phase, delay = 0 }: { from: number; to: number; phase: Phase; delay?: number }) {
  const reduced = prefersReducedMotion()
  const [target, setTarget] = useState(phase === 'done' || reduced ? to : from)
  useEffect(() => {
    if (reduced) { setTarget(to); return }
    if (phase !== 'play') { setTarget(phase === 'done' ? to : from); return }
    setTarget(from)
    const timer = window.setTimeout(() => setTarget(to), delay)
    return () => window.clearTimeout(timer)
  }, [phase, from, to, delay, reduced])
  const low = Math.min(from, to)
  const values = Math.abs(to - from) <= 12
    ? Array.from({ length: Math.abs(to - from) + 1 }, (_, i) => low + i)
    : [...new Set([from, to])].sort((a, b) => a - b)
  const index = Math.max(0, values.indexOf(target))
  return <span className={s.odo} data-moving={String(phase === 'play' && from !== to)}>
    <span className={s.odoCol} data-instant={String(phase === 'before')}
      style={{ transform: `translateY(${-index * 1.2}em)` }} aria-hidden>
      {values.map(value => <span key={value}>{value}</span>)}
    </span>
    <span className={s.srOnly}>{to}</span>
  </span>
}

function dotTip(dot: DotModel): ReactNode {
  const ways = dot.ways.map(way => tr(WAY_LABEL[way])).join(' · ')
  return <span className={s.tip}>
    <strong>{dot.name}</strong>
    <span>{ways ? trf('练过：{0}', [ways]) : tr('还没练过')}</span>
    {dot.attention && <span>{dot.attention === 'due' ? tr('该复习了') : tr('上次没答好')}</span>}
  </span>
}

interface DotProps {
  dot: DotModel
  index: number
  phase: Phase
  hotWay: PracticeWay | null
  hot: boolean
  glow?: boolean
  onHover?: (id: number | null) => void
  onOpen?: (id: number) => void
}

function Dot({ dot, index, phase, hotWay, hot, glow, onHover, onOpen }: DotProps) {
  const up = dot.change === 'lit' || dot.change === 'deepened'
  const base = phase === 'before' ? dot.prevLevel : phase === 'play' && up ? dot.prevLevel : dot.level
  const fill = phase === 'before' ? dot.prevLevel : phase === 'play' && !up && dot.change !== 'none' ? dot.prevLevel : dot.level
  const showRing = !!dot.attention && !(phase === 'before' && dot.attentionNew)
  const dim = hotWay != null && !dot.ways.includes(hotWay)
  const props = {
    className: s.dot,
    style: { '--i': index } as CSSProperties,
    'data-change': phase === 'play' ? dot.change : 'none',
    'data-dim': String(dim),
    'data-hot': String(hot || (hotWay != null && !dim)),
    'data-glow': String(!!glow),
    'aria-label': `${dot.name}${dot.ways.length ? '' : ' · ' + tr('还没练过')}`,
    onMouseEnter: () => onHover?.(dot.id),
    onMouseLeave: () => onHover?.(null),
    onFocus: () => onHover?.(dot.id),
    onBlur: () => onHover?.(null),
  }
  const inner = <>
    <span className={s.base} data-level={base} />
    <span className={s.fill} data-level={fill} />
    {showRing && <svg className={s.ring} viewBox="0 0 24 24" data-new={String(dot.attentionNew)} aria-hidden>
      <circle cx="12" cy="12" r="11" pathLength={1} />
    </svg>}
  </>
  return <Tooltip label={dotTip(dot)}>
    {onOpen
      ? <button type="button" {...props} onClick={() => onOpen(dot.id)}>{inner}</button>
      : <span tabIndex={0} {...props}>{inner}</span>}
  </Tooltip>
}

function Check() {
  return <svg className={s.check} viewBox="0 0 12 12" aria-hidden><path d="M2.2 6.4 4.8 8.8 9.8 3.4" pathLength={1} /></svg>
}

function summaryText(diff: ProgressDiff): ReactNode {
  const lit = joinNames(diff.litNames, 3, tr('、'))
  const attn = joinNames(diff.attentionNames, 2, tr('、'))
  const main = diff.litNames.length
    ? <>{tr('这次新练到')} <b>{lit.shown}</b>{lit.rest > 0 && <> {trf('等 {0} 个', [diff.litNames.length])}</>}</>
    : diff.againCount
      ? trf('这 {0} 个知识点又练了一遍', [diff.againCount])
      : diff.observedAfter ? tr('练习已记下') : tr('还没练过这一章的知识点')
  return <>
    {main}
    {diff.attentionNames.length > 0 && <span className={s.attn}>
      {' · '}{trf('{0} 个要再看看：{1}', [diff.attentionNames.length, attn.shown + (attn.rest ? '…' : '')])}
    </span>}
  </>
}

function plainSummary(diff: ProgressDiff): string {
  const parts = [trf('已练过 {0} / {1} 个知识点', [diff.observedAfter, diff.total])]
  if (diff.litNames.length) parts.push(tr('这次新练到') + ' ' + diff.litNames.join(tr('、')))
  if (diff.attentionNames.length) parts.push(trf('{0} 个要再看看：{1}', [diff.attentionNames.length, diff.attentionNames.join(tr('、'))]))
  return parts.join('，')
}

export interface ConceptProgressProps {
  before?: ChapterProgressSnapshot | null
  after: ChapterProgressSnapshot | null | undefined
  /** One play per result (attempt/event id); omit to render statically. */
  playKey?: string | number | null
  /** Shown beside "知识点", e.g. the chapter title. */
  title?: ReactNode
  /** Rendered when the chapter has no extracted concepts yet. */
  emptyAction?: ReactNode
  onConceptOpen?: (id: number) => void
  className?: string
}

/** The "change" panel for evaluations, chapter quizzes and chapter reviews. */
export function ConceptProgress({ before, after, playKey, title, emptyAction, onConceptOpen, className }: ConceptProgressProps) {
  const diff = useMemo(() => diffProgress(before, after), [before, after])
  const changedCount = diff.dots.filter(dot => dot.change !== 'none').length
  const stagger = staggerFor(changedCount)
  const waveEnd = T_DOTS + Math.max(0, changedCount - 1) * stagger + 560
  const ringAt = waveEnd - 160
  const summaryAt = Math.max(waveEnd, T_DOTS + T_TICK + 760) + 60
  const { phase, ref, replay } = usePhase<HTMLDivElement>(diff, playKey, summaryAt + 420)
  const [hotWay, setHotWay] = useState<PracticeWay | null>(null)
  const [hotDot, setHotDot] = useState<number | null>(null)
  const hotDotWays = diff.dots.find(dot => dot.id === hotDot)?.ways ?? []
  if (!after && !before) return null
  const order = new Map(diff.dots.filter(dot => dot.change !== 'none').map((dot, i) => [dot.id, i]))
  const style = {
    '--t0': `${T_DOTS}ms`, '--stagger': `${stagger}ms`, '--ring-at': `${ringAt}ms`,
    '--way-at': `${T_WAYS}ms`, '--summary-at': `${summaryAt}ms`,
  } as CSSProperties
  const waysShown = phase === 'before' ? diff.waysBefore : diff.waysAfter
  return <TooltipProvider><div ref={ref} className={cx(s.panel, className)} style={style} data-phase={phase}
    role="group" aria-label={tr('知识点进展')} data-feedback-progress="">
    <div className={s.head}>
      <span className={s.label}>{title ? <b>{title}</b> : tr('知识点进展')}</span>
      {!diff.noConcepts && <span className={s.count}>
        {tr('已练过')}{' '}
        <strong><Odometer from={diff.observedBefore} to={diff.observedAfter} phase={phase} delay={T_DOTS + T_TICK} /></strong>
        {' / '}{diff.total}
      </span>}
    </div>
    {diff.noConcepts
      ? <p className={s.empty}>{tr('这一章还没拆出知识点')}{emptyAction && <> · {emptyAction}</>}</p>
      : <div className={s.dots} data-rows={diff.dots.length > 8 ? '2' : '1'}>
        {diff.dots.map(dot => <Dot key={dot.id} dot={dot} index={order.get(dot.id) ?? 0} phase={phase}
          hotWay={hotWay} hot={hotDot === dot.id} onHover={setHotDot} onOpen={onConceptOpen} />)}
      </div>}
    <div className={s.ways} role="list" aria-label={tr('练习方式')}>
      {PRACTICE_WAYS.map(way => {
        const lit = waysShown.has(way) || (phase === 'play' && diff.waysAfter.has(way))
        const fresh = diff.waysAfter.has(way) && !diff.waysBefore.has(way)
        return <span key={way} role="listitem" className={s.way} data-lit={String(lit)} data-new={String(fresh)}
          data-hot={String(hotDotWays.includes(way))}
          onMouseEnter={() => setHotWay(way)} onMouseLeave={() => setHotWay(null)}>
          <Check /><span>{tr(WAY_LABEL[way])}</span>
        </span>
      })}
    </div>
    {!diff.noConcepts && <p className={s.summary}>{summaryText(diff)}</p>}
    <span className={s.srOnly} aria-live="polite">{phase === 'before' ? '' : plainSummary(diff)}</span>
    {diff.changed && phase === 'done' && playKey != null && <Tooltip label={tr('重播变化')}>
      <button type="button" className={s.replay} onClick={replay} aria-label={tr('重播变化')}><RotateCcw size={14} /></button>
    </Tooltip>}
  </div></TooltipProvider>
}

export interface ConceptDotsMiniProps {
  before?: ChapterProgressSnapshot | null
  after: ChapterProgressSnapshot | null | undefined
  playKey?: string | number | null
  /** Concepts that changed since the learner last looked (pulse twice). */
  glowIds?: ReadonlySet<number>
  showCount?: boolean
  max?: number
  className?: string
}

/** Compact dots for lists, chat records and the Today card. */
export function ConceptDotsMini({ before, after, playKey, glowIds, showCount = true, max = 15, className }: ConceptDotsMiniProps) {
  const diff = useMemo(() => diffProgress(before, after), [before, after])
  const changedCount = diff.dots.filter(dot => dot.change !== 'none').length
  const stagger = staggerFor(changedCount)
  const { phase, ref } = usePhase<HTMLSpanElement>(diff, playKey, T_DOTS + changedCount * stagger + 900)
  if (diff.noConcepts || !diff.dots.length) return null
  const order = new Map(diff.dots.filter(dot => dot.change !== 'none').map((dot, i) => [dot.id, i]))
  const style = { '--t0': `${T_DOTS}ms`, '--stagger': `${stagger}ms`, '--ring-at': '700ms' } as CSSProperties
  return <TooltipProvider><span ref={ref} className={cx(s.mini, className)} style={style} data-phase={phase}>
    <span className={s.dots}>
      {diff.dots.slice(0, max).map(dot => <Dot key={dot.id} dot={dot} index={order.get(dot.id) ?? 0} phase={phase}
        hotWay={null} hot={false} glow={glowIds?.has(dot.id)} />)}
    </span>
    {showCount && <span className={s.miniCount}>
      <Odometer from={diff.observedBefore} to={diff.observedAfter} phase={phase} delay={T_DOTS + T_TICK} />
      {' / '}{diff.total}
    </span>}
  </span></TooltipProvider>
}

/** Glow ids per chapter for concepts that moved since this device last saw them. */
export function useSinceLastVisit(scope: string | null, snapshots: Array<Pick<ChapterProgressSnapshot, 'chapter_id' | 'concepts'>>) {
  const signature = snapshots.map(snap => `${snap.chapter_id}:${(snap.concepts ?? []).map(c => c.id + '.' + c.ways.length).join(',')}`).join('|')
  const glow = useMemo(
    () => scope ? glowSinceLastVisit(readSeen(scope), snapshots) : new Map<number, Set<number>>(),
    [scope, signature],
  )
  useEffect(() => {
    if (!scope || !snapshots.length) return
    // Remember after the glow has played, so a quick re-render still shows it.
    const timer = window.setTimeout(() => writeSeen(scope, snapshots), 3200)
    return () => window.clearTimeout(timer)
  }, [scope, signature])
  return glow
}
