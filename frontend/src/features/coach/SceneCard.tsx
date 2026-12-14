import { useEffect, useMemo, useState, type CSSProperties } from 'react'
import { ChevronLeft, ChevronRight, Pause, Play, Quote, RotateCcw } from 'lucide-react'
import { tr } from '../../i18n'
import { extent, pathTrace, sortTrace, type Scene } from './demoScenes'
import { curveView, sectionView } from './SceneGeometry'
import { pathView, sortView } from './SceneAlgorithms'
import s from './teachingDemo.module.css'
import v from './scene.module.css'

function timeline(spec: Scene) {
  switch (spec.scene) {
    case 'curve': {
      const [min,max,initial]=spec.x
      return { min,max,initial,goal:spec.anchor ?? max,stops:spec.anchor===null ? [] : [spec.anchor],view:(x: number)=>curveView(spec,x) }
    }
    case 'section': {
      const max=extent(spec)-.01
      const levels=spec.normal.reduce((values,c,i)=>values.flatMap(n=>[n+c*spec.half[i],n-c*spec.half[i]]),[0])
      const stops=[...new Set([0,...levels])].filter(n=>Math.abs(n)<max).sort((a,b)=>a-b)
      return { min:-max,max,initial:spec.t,goal:max,stops,view:(t: number)=>sectionView(spec,t) }
    }
    case 'path': {
      const frames=pathTrace(spec)
      return { min:0,max:frames.length-1,initial:0,goal:frames.length-1,stops:[],view:(i: number)=>pathView(spec,frames,i) }
    }
    case 'sort': {
      const frames=sortTrace(spec)
      return { min:0,max:frames.length-1,initial:0,goal:frames.length-1,stops:[],view:(i: number)=>sortView(spec,frames,i) }
    }
  }
}

export function SceneCard({spec,onQuote}: {spec: Scene; onQuote:(text:string)=>boolean}) {
  const { min,max,initial,goal,view,stops }=useMemo(()=>timeline(spec),[spec])
  const [position, setPosition]=useState(initial)
  const [from,setFrom]=useState<number | null>(null)
  const [quoted,setQuoted]=useState<number | null>(null)
  const [reduced,reduce]=useState(()=>window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false)
  const discrete=spec.scene==='path' || spec.scene==='sort'
  const playing=from!==null
  const frame=view(position)
  const observation='observation' in frame && typeof frame.observation==='string' ? frame.observation : ''
  const start=initial===goal ? min : initial
  const seek=(p:number)=>{ setFrom(null); setPosition(Math.min(max,Math.max(min,+p.toFixed(discrete ? 3 : 2)))) }

  useEffect(()=>{
    const mq=window.matchMedia?.('(prefers-reduced-motion: reduce)')
    const change=()=>{ reduce(!!mq?.matches); setFrom(null) }
    const hide=()=>{ if (document.hidden) setFrom(null) }
    mq?.addEventListener?.('change',change)
    document.addEventListener('visibilitychange',hide)
    return ()=>{ mq?.removeEventListener?.('change',change); document.removeEventListener('visibilitychange',hide) }
  },[])
  useEffect(()=>{
    if (quoted===null) return
    const id=window.setTimeout(()=>setQuoted(null),1800)
    return ()=>window.clearTimeout(id)
  },[quoted])
  useEffect(()=>{
    if (from===null) return
    let id: number
    const begin=performance.now()
    const duration=discrete ? (goal-from)*(spec.scene==='path' ? 1900 : 1150) : 6800
    const pauses=spec.scene==='section' ? stops.filter(n=>n>from) : []
    const tick=(now:number)=>{
      let elapsed=now-begin
      for (const stop of pauses) {
        const arrival=duration*(stop-from)/(goal-from)
        if (elapsed<=arrival) break
        elapsed=Math.max(arrival,elapsed-(stop===0 ? 1000 : 450))
      }
      const t=Math.min(1,Math.max(0,elapsed/duration))
      const pos=from+(goal-from)*t
      // During playback, pause at each completed event. Manual seeking is always linear.
      if (discrete) {
        const left=Math.floor(pos), base=Math.max(from,left)
        setPosition(t===1 ? goal : base+Math.max(0,(pos-base-.42*(left+1-base))/.58))
      } else setPosition(t===1 ? goal : +pos.toFixed(2))
      if (t<1) id=requestAnimationFrame(tick)
      else setFrom(null)
    }
    id=requestAnimationFrame(tick)
    return ()=>cancelAnimationFrame(id)
  },[from,goal,discrete,spec.scene,stops])

  const play=()=>{
    if (playing) { setFrom(null); return }
    const p=position===goal ? start : position
    if (reduced) {
      if (position===goal) seek(start)
      else if (discrete) seek(Math.floor(p)+1)
      else {
        const dest=p+Math.sign(goal-p)*Math.min(Math.abs(goal-p),(max-min)/16)
        seek(stops.find(n=>n>p && n<=dest) ?? dest)
      }
    } else { setPosition(p); setFrom(p) }
  }
  const action=playing ? tr('暂停') : position===goal ? tr('重播') : reduced ? tr('下一步') : tr('播放')
  const step=discrete ? .001 : .01
  return <section className={s.card} data-no-recall-hotkeys="" data-scene={spec.scene} aria-label={frame.name}>
    <div className={v.canvas}>
      <div className={v.heading}>
        <strong>{frame.name}</strong>
        <button type="button" className={v.reset} title={tr('重置')} aria-label={tr('重置')} onClick={()=>seek(initial)}><RotateCcw /></button>
      </div>
      {frame.picture}
    </div>
    <div className={s.body}>
      <div className={s.row}>
        <strong>{frame.title}</strong>
        <button type="button" className={s.quote} onClick={()=>{ if (onQuote(frame.quote)) setQuoted(position) }}>
          <Quote aria-hidden />{quoted===position ? tr('已引用') : tr('引用这一步')}
        </button>
      </div>
      <p className={`${s.wait} ${v.detail}`}>{frame.detail}
        {observation && <><br />{observation}</>}
      </p>
      <div className={s.control}>
        <div className={v.transport}>
          {discrete && <button type="button" aria-label={tr('上一步')} disabled={position<=min} onClick={()=>seek(Math.ceil(position)-1)}><ChevronLeft /></button>}
          <button type="button" className={v.start} aria-label={action} title={action} onClick={play}>
            {playing ? <Pause /> : position===goal ? <RotateCcw /> : <Play />}
          </button>
          {discrete && !reduced && <button type="button" aria-label={tr('下一步')} disabled={position>=max} onClick={()=>seek(Math.floor(position)+1)}><ChevronRight /></button>}
        </div>
        <label>
          <span className={s.row}>{frame.label}<b>{frame.value}</b></span>
          <span className={v.rail}>
          {stops.filter(n=>min<n && n<max).map(n=>{
            const f=(n-min)/(max-min)
            return <i key={n} style={{left:`calc(${100*f}% + ${10.5-21*f}px)`}} />
          })}
          <input type="range" min={min} max={max} step={step} value={position} aria-label={frame.label}
            aria-valuetext={`${frame.value}，${frame.title}，${frame.detail} ${observation}`.trim()}
            style={{'--fill':`${100*(position-min)/(max-min)}%`} as CSSProperties}
            onPointerDown={()=>setFrom(null)} onChange={e=>{
              const el=e.currentTarget, p=el.valueAsNumber
              const near=stops.find(n=>Math.abs(n-p)*el.clientWidth/(max-min)<2)
              seek(el.matches(':active') && el.clientWidth>0 ? near ?? p : p)
            }}
            onKeyDown={e=>{
              if (!discrete || !['ArrowLeft','ArrowDown','ArrowRight','ArrowUp'].includes(e.key)) return
              e.preventDefault()
              seek(e.key==='ArrowLeft' || e.key==='ArrowDown' ? Math.ceil(position)-1 : Math.floor(position)+1)
            }} />
          </span>
        </label>
      </div>
    </div>
  </section>
}
