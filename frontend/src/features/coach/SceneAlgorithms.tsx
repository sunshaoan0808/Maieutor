import { useMemo } from 'react'
import { tr, trf } from '../../i18n'
import { pathTrace, sortTrace, type Graph, type Sort } from './demoScenes'
import { num } from './SceneGeometry'
import s from './scene.module.css'

// Fit a small graph on a convex ring. Prefer uncrossed edges, then shorter ones.
function layout({nodes,edges}: Graph) {
  const points = nodes.map((_,i) => {
    const theta = 2*Math.PI*i/nodes.length
    return [240-190*Math.cos(theta),155-91*Math.sin(theta)]
  })
  let best = Infinity, order = nodes
  function visit(ids: string[], rest: string[]) {
    if (rest.length) {
      rest.forEach(n => visit([...ids,n],rest.filter(m=>m!==n)))
      return
    }
    let score = 0
    const links = edges.map(([u,v]) => [ids.indexOf(u),ids.indexOf(v)].sort((a,b)=>a-b))
    for (const [a,b] of links) {
      score += Math.hypot(points[a][0]-points[b][0],points[a][1]-points[b][1])
      for (const [c,d] of links) if (a<c && c<b && b<d) score += 4000
    }
    if (score<best) { best=score; order=ids }
  }
  visit([nodes[0]],nodes.slice(1))
  const coords = Object.fromEntries(order.map((n,i)=>[n,points[i]]))
  // Put distances outside the ring so they never hide a short vertical edge.
  const offsets = Object.fromEntries(nodes.map(n=>[n,coords[n][1]<155 ? -39 : 39]))
  const labels: number[][] = []
  for (const [u,v] of edges) {
    const [x,y]=coords[u], [dx,dy]=coords[v]
    const choices = [.5,.38,.62,.27,.73].map(f=>[x+(dx-x)*f,y+(dy-y)*f])
    const clearance = ([a,b]: number[]) => Math.min(...[...points,...labels].map(([i,j])=>Math.hypot(a-i,b-j)))
    labels.push(choices.find(p=>clearance(p)>45) ?? choices.sort((a,b)=>clearance(b)-clearance(a))[0])
  }
  return { coords, labels, offsets }
}

type PathFrames = ReturnType<typeof pathTrace>
export function pathView(spec: Graph, frames: PathFrames, position: number) {
  const i = Math.floor(position), frame=frames[i], target=spec.nodes[spec.nodes.length-1]
  const active = frame.fixed[i-1]
  const done = i===frames.length-1
  const route = frame.paths[target]
  const title = done ? trf('最短距离已确定：{0}', [frame.dist[target]])
    : route ? trf('到 {0} 的暂定距离：{1}', [target,frame.dist[target]])
      : trf('从 {0} 出发，尚未到达 {1}', [spec.nodes[0],target])
  const changes = frame.changed.map(v=>`${v}: ${num(frames[i-1].dist[v])} → ${frame.dist[v]}`)
  const detail = done ? route.join(' → ') : !active ? tr('点旁是从起点出发的距离，线上是边权。')
    : [trf('确定 {0}', [active]),changes.join(' · ') || tr('没有更短的路径')].join(' · ')
  const name = `Dijkstra · ${spec.nodes[0]} → ${target}`
  const value = `${i} / ${frames.length-1}`
  return { name, title, detail, value, label:tr('已确定节点'),
    quote:`${name} · ${value}\n${spec.edges.map(([a,b,w])=>`${a}–${b}: ${w}`).join('，')}\n${title} · ${detail}\n${tr('已确定节点')}: ${frame.fixed.join(' → ') || '∅'}`,
    picture:<GraphPlot spec={spec} frames={frames} position={position} /> }
}

function GraphPlot({ spec, frames, position }: {spec: Graph; frames: PathFrames; position: number}) {
  const { coords, labels, offsets } = useMemo(()=>layout(spec),[spec])
  const i=Math.floor(position), t=position-i, current=frames[i], next=frames[i+1]
  const target=spec.nodes[spec.nodes.length-1], active=next?.fixed[i]
  const route=current.paths[target] ?? current.paths[current.changed[0]] ?? []
  const tone = current.fixed.includes(target) ? 'var(--mx-success)' : 'var(--mx-evidence)'
  return <svg viewBox="0 0 480 310" aria-hidden="true">
    {spec.edges.map(([a,b],k)=>{
      const [x,y]=coords[a], [u,v]=coords[b]
      const hot=route.includes(a) && route.includes(b) && Math.abs(route.indexOf(a)-route.indexOf(b))===1
      const forward=a===active && next?.changed.includes(b), backward=b===active && next?.changed.includes(a)
      const f=forward ? t : 1-t
      return <g key={k}>
        <line x1={x} y1={y} x2={u} y2={v} stroke={hot ? tone : 'var(--mx-text-3)'} opacity={hot ? 1 : .5} strokeWidth={hot ? 4 : 2} />
        {t>0 && (forward || backward) && <>
          <line x1={forward ? x : u} y1={forward ? y : v} x2={x+(u-x)*f} y2={y+(v-y)*f} stroke="var(--mx-info)" strokeWidth="4" />
          <circle cx={x+(u-x)*f} cy={y+(v-y)*f} r="6" className={s.dot} />
        </>}
      </g>
    })}
    {spec.edges.map((edge,k)=><g key={k} transform={`translate(${labels[k]})`}>
      <circle r="15" fill="var(--mx-surface)" />
      <text y="6" className={s.muted}>{edge[2]}</text>
    </g>)}
    {spec.nodes.map(n=>{
      const fixed=current.fixed.includes(n), color=n===target ? tone : 'var(--mx-info)'
      return <g key={n} transform={`translate(${coords[n]})`}>
        {n===active && t>0 && <circle r={25+7*Math.sin(t*Math.PI)} fill="var(--mx-info)" opacity=".18" />}
        <circle r="21" stroke={color} strokeWidth="2.6" fill={fixed ? color : 'var(--mx-surface)'} />
        <text y="7" style={{fill:fixed ? 'var(--mx-surface)' : color}}>{n}</text>
        <rect x="-23" y={offsets[n]-14} width="46" height="28" rx="9" fill="var(--mx-surface)" stroke="var(--mx-border-strong)" />
        <text y={offsets[n]+7} style={{fill:current.changed.includes(n) ? tone : 'var(--mx-text)'}}>{num(current.dist[n])}</text>
      </g>
    })}
  </svg>
}

export function sortView(spec: Sort, frames: ReturnType<typeof sortTrace>, position: number) {
  const insert=spec.method==='insertion', i=Math.floor(position), t=position-i
  const current=frames[i], next=frames[i+1], done=!next
  const pair=next?.pair ?? [], { values }=spec
  const px=442/values.length, width=Math.min(76,px-8), max=Math.max(...values)
  const name=insert ? tr('插入排序') : tr('冒泡排序')
  const title=done ? tr('已按从小到大排好') : trf('比较 {0} 和 {1}',pair.map(id=>values[id]))
  const detail=done ? current.ids.map(id=>values[id]).join(' ≤ ')
    : next.swapped ? tr('左边较大，交换这两个数。') : values[pair[0]]===values[pair[1]] ? tr('数值相等，保留原来的顺序。') : tr('左边较小，保持顺序。')
  const value=`${i} / ${frames.length-1}`
  const start=insert ? 0 : values.length-current.sorted
  const progress=t*t*(3-2*t)
  const picture=<svg viewBox="0 0 480 278" aria-hidden="true">
    {current.sorted>0 && <rect x={19+start*px} y="24" width={px*current.sorted} height="214" rx="14" fill="var(--mx-success-soft)" />}
    {values.map((n,id)=>{
      const from=current.ids.indexOf(id), to=next ? next.ids.indexOf(id) : from
      const x=19+(from+.5+(to-from)*progress)*px, height=42+107*n/max
      const dy=(to-from)*Math.sin(Math.PI*t)*31
      const focus=pair.includes(id), sorted=from>=start && from<start+current.sorted
      const color=focus ? 'var(--mx-evidence)' : sorted ? 'var(--mx-success)' : 'var(--mx-info)'
      return <g key={id} transform={`translate(${x},${206-dy})`}>
        <rect x={-width/2} y={-height} height={height} width={width} rx="12" fill={color} opacity={focus ? .95 : .17} stroke={color} strokeWidth="2" />
        <text y={-height+28} style={{fill:focus ? 'var(--mx-surface)' : color}}>{n}</text>
        {values.indexOf(n)!==values.lastIndexOf(n) && <text y="21" className={s.muted}>{String.fromCharCode(65+id)}</text>}
      </g>
    })}
    <text x="240" y="265" className={s.muted}>{insert ? trf('左侧有序：{0} 项',[current.sorted]) : trf('右侧就位：{0} 项',[current.sorted])}</text>
  </svg>
  return { name, title, detail, value, label:tr('已完成比较'), picture,
    quote:`${name} · ${value}\n[${values.join(', ')}] → [${current.ids.map(id=>values[id]).join(', ')}]\n${title} · ${detail}` }
}
