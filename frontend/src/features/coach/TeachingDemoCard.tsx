import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { Pause, Play, Quote, RotateCcw } from 'lucide-react'
import { tr, trf } from '../../i18n'
import { expression, schedule, type DemoSpec } from './teachingDemo'
import type { Scene } from './demoScenes'
import { SceneCard } from './SceneCard'
import s from './teachingDemo.module.css'

const decimal = (n: number) => String(Math.round(n * 100) / 100)
const duration = (n: number, unit: string) => `${decimal(n)} ${unit}`

function Track({ name, plan, maximum, unit, time }: {
  name: string; plan: ReturnType<typeof schedule>; maximum: number; unit: string; time: number | null
}) {
  const [selected, setSelected] = useState<string | null>(null)
  const percent = (n: number) => `${n * 100 / maximum}%`
  const { spans, total, fork } = plan
  const active = spans.find((span, i) => `${i}:${span.label}` === selected)
  const describe = (span: typeof spans[number]) => `${span.wait ? tr('等待') : span.label} · ${duration(span.end - span.start, unit)}`
  return <div className={s.track}>
    <div className={s.row}>
      <strong>{name}</strong>
      {active && <span className={s.focus}>{describe(active)}</span>}
      <b>{duration(total, unit)}</b>
    </div>
    <div className={s.lanes} data-fork={!!fork}>
      {fork && [fork.start, fork.end].map(n => <i key={n} className={s.join} style={{ left: percent(n) }} />)}
      {spans.map((span, i) => {
        const elapsed = time == null ? 1 : Math.max(0, Math.min(1, (time - span.start) / (span.end - span.start)))
        const title = describe(span)
        const key = `${i}:${span.label}`
        return <button key={key} type="button" className={s.span} data-wait={span.wait}
          data-variable={span.variable} aria-label={title} title={title} aria-pressed={selected === key}
          onClick={() => setSelected(prev => prev === key ? null : key)}
          style={{ left: percent(span.start), width: percent(span.end - span.start), top: span.lane ? 'var(--pitch)' : 0,
            '--played': `${elapsed * 100}%` } as CSSProperties}>
          <span className={s.long}>{span.wait ? tr('等待') : span.label}</span>
          <span className={s.short}>{decimal(span.end - span.start)}</span>
        </button>
      })}
      {time !== null && <i className={s.clock} style={{ left: percent(Math.min(time, total)) }} />}
    </div>
    <div className={s.formula}>{spans.filter(span => !span.wait).map((span,i) =>
      <span key={i} data-variable={span.variable}>{span.label} {decimal(span.end-span.start)}</span>)}
    </div>
  </div>
}

export function TeachingDemoCard({ spec, onQuote }: { spec: DemoSpec | Scene; onQuote: (text: string) => boolean }) {
  return spec.v === 2 ? <SceneCard spec={spec} onQuote={onQuote} /> : <FlowCard spec={spec} onQuote={onQuote} />
}

function FlowCard({ spec, onQuote }: { spec: DemoSpec; onQuote: (text: string) => boolean }) {
  const [min, max, initial] = spec.x
  const [x, setX] = useState(initial)
  const [time, setTime] = useState<number | null>(null)
  const [playing, setPlaying] = useState(false)
  const [quoted, setQuoted] = useState<number | null>(null)
  const [reduced, setReduced] = useState(() => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false)
  const clock = useRef(0)
  const unit = { ms: tr('毫秒'), s: tr('秒'), min: tr('分钟'), h: tr('小时') }[spec.unit]
  const plans = useMemo(() => spec.plans.map(plan => schedule(plan, x)), [spec, x])
  const maximum = useMemo(() => Math.max(...spec.plans.map(plan => schedule(plan, max).total)), [spec, max])
  const [a,b] = plans.map(plan => plan.total)
  const end = Math.max(a,b)
  const delta = Math.round((a - b) * 100) / 100
  const verdict = delta === 0 ? trf('同时完成，都是 {0}', [duration(a, unit)])
    : trf('{0} 快 {1}', [spec.names[delta < 0 ? 0 : 1], duration(Math.abs(delta), unit)])
  const parallel = plans.find(plan => plan.fork)
  const waiting = parallel?.spans.find(span => span.wait)
  const waited = waiting && parallel?.spans.find(span => !span.wait && span.lane === waiting.lane && span.end === waiting.start)
  const waitText = waiting && waited ? trf('「{0}」完成后，还要等 {1}。', [waited.label, duration(waiting.end-waiting.start, unit)]) : tr('两支同时完成，无需等待。')

  useEffect(() => {
    if (quoted == null) return
    const id = window.setTimeout(() => setQuoted(null), 2000)
    return () => window.clearTimeout(id)
  }, [quoted])

  useEffect(() => {
    const mq = window.matchMedia?.('(prefers-reduced-motion: reduce)')
    const change = () => { setReduced(!!mq?.matches); setPlaying(false) }
    const hide = () => { if (document.hidden) setPlaying(false) }
    mq?.addEventListener?.('change', change)
    document.addEventListener('visibilitychange', hide)
    return () => { mq?.removeEventListener?.('change', change); document.removeEventListener('visibilitychange', hide) }
  }, [])

  useEffect(() => {
    if (!playing) return
    const start = performance.now(), from = clock.current
    let frame: number
    const tick = (now: number) => {
      clock.current = Math.min(end, from + Math.max(0, now - start) * end / 4600)
      setTime(clock.current)
      if (clock.current >= end) setPlaying(false)
      else frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [playing, end])

  const play = () => {
    if (reduced) {
      const stops = [...new Set(plans.flatMap(plan => plan.spans.map(span => span.end)))].sort((l,r) => l-r)
      setTime(stops.find(stop => stop > (time ?? 0)) ?? null)
      return
    }
    clock.current = time == null || time >= end ? 0 : time
    setPlaying(p => !p)
  }
  const quote = () => {
    const summary = spec.plans.map((plan,i) => `${spec.names[i]}: ${expression(plan,x)} = ${duration(plans[i].total, unit)}`)
    const lines = [`${spec.label}: ${duration(x, unit)}`, ...summary, verdict]
    if (parallel) lines.push(waitText)
    if (onQuote(lines.join('\n'))) setQuoted(x)
  }
  const icon = playing ? <Pause /> : time === end ? <RotateCcw /> : <Play />
  return <section className={s.card} data-no-recall-hotkeys="" aria-label={spec.label}>
    <div className={s.plot}>
      {plans.map((plan,i) => <Track key={i} name={spec.names[i]} plan={plan} maximum={maximum} unit={unit} time={time} />)}
    </div>
    <div className={s.body}>
      <div className={s.row}>
        <strong>{verdict}</strong>
        <button type="button" className={s.quote} onClick={quote}><Quote aria-hidden />{quoted === x ? tr('已引用') : tr('引用这一步')}</button>
      </div>
      {parallel && <p className={s.wait}>{waitText}</p>}
      <div className={s.control}>
        <button className={s.play} type="button" onClick={play}>{icon}
          {playing ? tr('暂停') : time === end ? tr('重播') : reduced ? tr('下一步') : time === null ? tr('播放') : tr('继续')}
        </button>
        <label>
          <span className={s.row}>{spec.label} <b>{duration(x, unit)}</b></span>
          <input type="range" min={min} max={max} step={0.1} value={x} aria-label={spec.label}
            aria-valuetext={`${duration(x, unit)}，${verdict}`}
            style={{ '--fill': `${100 * (x - min) / (max - min)}%` } as CSSProperties}
            onPointerDown={() => setPlaying(false)}
            onChange={e => { setPlaying(false); setTime(null); setX(e.target.valueAsNumber) }} />
        </label>
      </div>
    </div>
  </section>
}
