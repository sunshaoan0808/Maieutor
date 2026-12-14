import { expect, it } from 'vitest'
import { curveAt, cutBox, pathTrace, sortTrace, validScene, type Graph, type Section } from './demoScenes'

it('cuts all twelve edges, merges coincident vertices, and measures true rather than projected angles', () => {
  const cube: Section = { v:2, scene:'section', half:[1,1,1], normal:[1,1,1], t:0 }
  for (let k=-299;k<=299;k++) {
    const t=k/100
    const { points, lengths, angles }=cutBox(cube,t)
    expect(points.length).toBe(Math.abs(t)<1 ? 6 : 3)
    for (const [x,y,z] of points) expect(x+y+z).toBeCloseTo(t,9)
    for (const a of angles) expect(a).toBeCloseTo(Math.abs(t)<1 ? 120 : 60,7)
    if (Math.abs(t)<1) {
      expect(Math.min(...lengths)).toBeCloseTo(Math.SQRT2*(1-Math.abs(t)))
      expect(Math.max(...lengths)).toBeCloseTo(Math.SQRT2*(1+Math.abs(t)))
    }
  }
  const box={...cube,half:[1,2,3],normal:[0,0,2]}
  expect(cutBox(box,1).lengths.sort()).toEqual([2,2,4,4])
  expect(cutBox({...cube,normal:[1,-1,0]},0).points).toHaveLength(4)
})

it('evaluates secants up to coincidence and takes the analytic derivative there',()=>{
  for (const x of [.99,1,1.01,2]) {
    const frame=curveAt({v:2, scene:'curve', coeff:[1,0,-2,0], x:[0,2,2], anchor:1},x)
    expect(frame.slope).toBeCloseTo(x*x+x-1,10)
    expect(frame.tangent).toBe(x===1)
    expect(frame.derivative).toBe(1)
  }
})

it('separates first discovery from settlement with zero-cost edges and ties',()=>{
  const graph: Graph={ v:2,scene:'path',nodes:['S','B','A','T'],edges:[['S','A',1],['S','B',1],['S','T',9],['A','T',0]] }
  const trace=pathTrace(graph)
  expect(trace.map(f=>f.dist.T)).toEqual([Infinity,9,9,1,1])
  expect(trace[3].fixed).toEqual(['S','B','A'])
  expect(trace[4].paths.T).toEqual(['S','A','T'])
  expect(validScene({...graph,edges:[...graph.edges,['T','A',9]]})).toBe(false)
  expect(validScene({...graph,edges:graph.edges.slice(1,3)})).toBe(false)
})

it('keeps equal elements stable and each reported sorted region ordered',()=>{
  for (const method of ['bubble','insertion'] as const) for (const values of [[6,2,5,2,4],[3,2,1],[4,4,4],[1,4,3,6,5,2]]) {
    const trace=sortTrace({v:2,scene:'sort',method,values})
    for (const frame of trace) {
      const ordered=(method==='insertion' ? frame.ids.slice(0,frame.sorted) : frame.ids.slice(values.length-frame.sorted)).map(i=>values[i])
      expect(ordered).toEqual([...ordered].sort((a,b)=>a-b))
    }
    expect(trace[trace.length-1].ids).toEqual(values.map((_,i)=>i).sort((a,b)=>values[a]-values[b]))
  }
})
