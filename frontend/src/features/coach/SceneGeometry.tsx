import { useId, useRef, useState } from 'react'
import { tr, trf } from '../../i18n'
import { curveAt, cutBox, type Curve, type Section } from './demoScenes'
import s from './scene.module.css'

export const num = (n: number) => Number.isFinite(n) ? String(+n.toFixed(4)) : '∞'
const list = (points: number[][]) => points.map(p => p.join(',')).join(' ')

function equation(coeff: number[], names: string[]) {
  return coeff.reduce((sum,n,i) => {
    if (!n) return sum
    const sign = n < 0 ? '−' : sum ? '+' : ''
    return sum + sign + (names[i] && Math.abs(n) === 1 ? '' : Math.abs(n)) + names[i]
  }, '') || '0'
}

export function curveView(spec: Curve, x: number) {
  const { y, p, slope, tangent, derivative } = curveAt(spec,x)
  const name = `y = ${equation(spec.coeff,['x³','x²','x',''])}`
  const title = tangent ? trf('切线斜率：{0}', [num(slope)]) : trf('割线斜率：{0}', [num(slope)])
  const detail = spec.anchor == null ? `P (${num(x)}, ${num(y(x))}) · f′(${num(x)}) = ${num(slope)}`
    : tangent ? tr('两点重合，割线不再存在。这里取的是斜率的极限。')
      : `Δy / Δx = ${+(y(x)-y(p)).toFixed(6)} / ${num(x-p)} · f′(${p}) = ${num(derivative)}`
  return { name, title, detail, label: tr('动点横坐标'), value: `x = ${num(x)}`,
    quote: `${name} · P (${p}, ${num(y(p))})${tangent ? '' : ` · Q (${x}, ${num(y(x))})`}\n${title}\n${detail}`,
    picture: <CurvePlot spec={spec} x={x} /> }
}

function CurvePlot({ spec, x }: { spec: Curve; x: number }) {
  const clip = useId()
  const { y, p, slope, tangent, derivative } = curveAt(spec,x)
  const [min,max] = spec.x, pad = (max-min)*.12
  const begin = min-pad, end = max+pad
  const xs = Array.from({length:181},(_,i) => begin+(end-begin)*i/180)
  const ys = xs.map(y), low = Math.min(...ys), high = Math.max(...ys)
  const X = (u: number) => 24+432*(u-begin)/(end-begin)
  const Y = (v: number) => 218-184*(v-low)/(high-low)
  const line = (m: number) => list([begin,end].map(u => [X(u),Y(y(p)+(u-p)*m)]))
  const label = (u: number, name: string) => <text x={X(u)} y={Y(y(u))+(Y(y(u)) < 48 ? 27 : -15)} className={s.halo}>{name}</text>
  return <svg viewBox="0 0 480 266" aria-hidden="true">
    <defs><clipPath id={clip}><rect x="12" y="10" width="456" height="222" rx="12" /></clipPath></defs>
    <g clipPath={`url(#${clip})`} fill="none" strokeWidth="1.6">
      {[0,1,2,3,4].map(i => <path key={i} stroke="var(--mx-hairline)" d={`M12 ${34+i*46}h456 M${24+i*108} 10v222`} />)}
      <path d={`M12 ${Y(0)}H468 M${X(0)} 10V232`} stroke="var(--mx-border-strong)" />
      {!tangent && <>
        <path d={`M${X(p)} ${Y(y(p))}H${X(x)}V${Y(y(x))}Z`} fill="var(--mx-evidence-soft)" stroke="var(--mx-evidence)" strokeDasharray="4 5" />
        <polyline points={line(derivative)} stroke="var(--mx-text-3)" strokeDasharray="6 6" />
      </>}
      <polyline points={list(xs.map((u,i) => [X(u),Y(ys[i])]))} stroke="var(--mx-info)" strokeWidth="4.5" strokeLinejoin="round" />
      <polyline points={line(slope)} stroke="var(--mx-evidence)" strokeWidth="3" />
      <path d={`M${X(x)} ${Y(y(x))}V232`} stroke="var(--mx-text-3)" strokeDasharray="3 4" />
    </g>
    <circle cx={X(p)} cy={Y(y(p))} r="7" className={s.dot} />
    <circle cx={X(x)} cy={Y(y(x))} r="13" fill="var(--mx-evidence-soft)" />
    <circle cx={X(x)} cy={Y(y(x))} r="7" className={s.dot} style={{fill:'var(--mx-evidence)'}} />
    {label(p,'P')}{!tangent && Math.abs(X(p)-X(x))>26 && label(x,'Q')}
    <text x={X(x)} y="255">{num(x)}</text>
  </svg>
}

type Cut = ReturnType<typeof cutBox>
const equal = (values: number[]) => Math.max(...values)-Math.min(...values)<1e-7
export function sectionView(spec: Section, t: number) {
  const cut = cutBox(spec,t)
  const { lengths, angles } = cut
  const regular = equal(lengths) && equal(angles)
  const name = `${equation(spec.normal,['x','y','z'])} = t`
  const title = regular ? [null,null,null,tr('等边三角形'),tr('正方形'),tr('正五边形'),tr('正六边形')][lengths.length]!
    : trf('截面有 {0} 条边', [lengths.length])
  const detail = trf('边长 {0} · 内角 {1}', [equal(lengths) ? num(lengths[0]) : `${num(Math.min(...lengths))} – ${num(Math.max(...lengths))}`,
    equal(angles) ? `${num(angles[0])}°` : `${num(Math.min(...angles))}° – ${num(Math.max(...angles))}°`])
  const diagonalCube = equal(spec.half) && equal(spec.normal.map(Math.abs))
  const observation = diagonalCube && lengths.length===6 && !regular ? tr('三条短边同时出现，内角仍然相等。') : ''
  return { name, title, detail, observation, label:tr('平面位置'), value:`t = ${num(t)}`,
    quote: `${tr('长方体')} ${spec.half.map(h=>2*h).join(' × ')} · ${name} = ${num(t)}\n${title} · ${detail}`,
    picture:<BoxPlot cut={cut} scale={Math.hypot(...spec.half)} /> }
}

function BoxPlot({ cut, scale }: { cut: Cut; scale: number }) {
  const [yaw, rotate] = useState(.3)
  const drag = useRef<{ x: number; start: number } | null>(null)
  const { vertices, edges, polygon, lengths } = cut
  const project = ([x,y,z]: number[]) => {
    const a = x*Math.cos(yaw)-y*Math.sin(yaw), b = x*Math.sin(yaw)+y*Math.cos(yaw)
    return [145+123*a/scale,135-123*(b*.55+z*Math.sqrt(1-.55**2))/scale]
  }
  const front = polygon.map(([x,y]) => [379+x*77/scale,121-y*77/scale])
  const facet = (points: number[][]) => <g>
    <polygon points={list(points)} fill="var(--mx-info)" fillOpacity=".21" stroke="var(--mx-info)" strokeWidth="3.5" strokeLinejoin="round" />
    {!equal(lengths) && points.map(([x,y],i) => lengths[i] < Math.min(...lengths)+1e-7 &&
      <line key={i} x1={x} y1={y} x2={points[(i+1)%points.length][0]} y2={points[(i+1)%points.length][1]} stroke="var(--mx-evidence)" strokeWidth="5" strokeLinecap="round" />)}
    {points.map(([x,y],i) => <circle key={i} cx={x} cy={y} r="4.6" className={s.dot} />)}
  </g>
  const axis = project([0,0,scale])
  const depth = ([x,y,z]: number[]) => z*.55-(x*Math.sin(yaw)+y*Math.cos(yaw))*Math.sqrt(1-.55**2)
  const visible = new Set<string>()
  const faces = [1,2,4].flatMap(bit=>{
    const [a,b]=[1,2,4].filter(n=>n!==bit)
    return [0,bit].map(base=>[base,base+a,base+a+b,base+b])
  }).filter(face=>face.reduce((sum,i)=>sum+depth(vertices[i]),0)>1e-8)
  for (const face of faces) face.forEach((i,k)=>visible.add([i,face[(k+1)%4]].sort().join()))
  const wires = (frontSide: boolean) => edges.filter(([i,j])=>visible.has(`${i},${j}`)===frontSide).map(([i,j])=>
    <polyline key={`${i}:${j}`} points={list([project(vertices[i]),project(vertices[j])])} fill="none" stroke="var(--mx-text-2)"
      strokeDasharray={frontSide ? undefined : '5 5'} opacity={frontSide ? .73 : .38} strokeWidth={frontSide ? 2 : 1.5} />)
  return <svg viewBox="0 0 480 286" className={s.rotate} role="group" tabIndex={0} aria-label={tr('左右拖动或按方向键旋转')}
    onKeyDown={e => { if (e.key==='ArrowLeft' || e.key==='ArrowRight') { e.preventDefault(); rotate(yaw+(e.key==='ArrowRight' ? .15 : -.15)) } }}
    onPointerDown={e => { if (!e.isPrimary || e.button) return; e.currentTarget.setPointerCapture(e.pointerId); drag.current={x:e.clientX,start:yaw} }}
    onPointerMove={e => { if (drag.current && e.isPrimary) rotate(drag.current.start+(e.clientX-drag.current.x)*.014) }}
    onLostPointerCapture={() => { drag.current=null }}>
    <ellipse cx="145" cy="249" rx="100" ry="10" fill="var(--mx-hover)" />
    <line x1={axis[0]} y1={axis[1]} x2={290-axis[0]} y2={270-axis[1]} stroke="var(--mx-info)" strokeDasharray="5 5" opacity=".55" />
    {wires(false)}
    {faces.map(face=><polygon key={face.join()} points={list(face.map(i=>project(vertices[i])))} fill="var(--mx-info)" opacity=".06" />)}
    {facet(polygon.map(project))}
    {wires(true)}
    <circle cx="379" cy="121" r="80" fill="var(--mx-surface)" stroke="var(--mx-border-strong)" strokeDasharray="4 5" />
    {facet(front)}
    <text x="379" y="232">{tr('截面正视图')}</text>
    <text className={s.muted} x="145" y="278">{tr('左右拖动旋转')}</text>
  </svg>
}
