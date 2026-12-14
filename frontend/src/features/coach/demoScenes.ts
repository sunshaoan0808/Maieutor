export type Curve = { v: 2; scene: 'curve'; coeff: number[]; x: number[]; anchor: number | null }
export type Section = { v: 2; scene: 'section'; half: number[]; normal: number[]; t: number }
export type Graph = { v: 2; scene: 'path'; nodes: string[]; edges: [string, string, number][] }
export type Sort = { v: 2; scene: 'sort'; method: 'bubble' | 'insertion'; values: number[] }
export type Scene = Curve | Section | Graph | Sort

const ints = (v: unknown, n: number, min: number, max: number): v is number[] =>
  Array.isArray(v) && v.length === n && v.every(i => Number.isInteger(i) && i >= min && i <= max)

export function validScene(value: unknown): value is Scene {
  if (!value || typeof value !== 'object') return false
  const spec = value as Scene
  const fields = Object.keys(spec).length
  if (spec.v !== 2) return false
  switch (spec.scene) {
    case 'curve': {
      const { x, coeff, anchor } = spec
      return fields === 5 && ints(coeff, 4, -9, 9) && !!(coeff[0] || coeff[1]) && ints(x, 3, -5, 5)
        && x[0] < x[1] && x[0] <= x[2] && x[2] <= x[1]
        && (anchor === null || (Number.isInteger(anchor) && x[0] <= anchor && anchor <= x[1] && anchor !== x[2]))
    }
    case 'section':
      return fields === 5 && ints(spec.half, 3, 1, 4) && ints(spec.normal, 3, -3, 3)
        && Number.isFinite(spec.t) && +spec.t.toFixed(2) === spec.t && Math.abs(spec.t) < extent(spec)
    case 'sort':
      return fields === 4 && ['insertion', 'bubble'].includes(spec.method) && Array.isArray(spec.values)
        && spec.values.length >= 3 && spec.values.length <= 8 && ints(spec.values, spec.values.length, 1, 99)
    case 'path': {
      const { nodes, edges } = spec
      if (fields !== 4 || !Array.isArray(nodes) || nodes.length < 3 || nodes.length > 6
        || !nodes.every(n => typeof n === 'string' && /^[A-Z]$/.test(n)) || new Set(nodes).size !== nodes.length
        || !Array.isArray(edges) || edges.length < nodes.length - 1 || edges.length > 8) return false
      const seen = new Set<string>()
      for (const edge of edges) {
        if (!Array.isArray(edge) || edge.length !== 3) return false
        const [a,b,w] = edge
        if (!nodes.includes(a) || !nodes.includes(b) || a === b || !Number.isInteger(w) || w < 0 || w > 99) return false
        seen.add([a,b].sort().join(''))
      }
      const reached = new Set([nodes[0]])
      for (let i=1; i<nodes.length; i++) for (const [a,b] of edges) {
        if (reached.has(a) || reached.has(b)) reached.add(a).add(b)
      }
      return seen.size === edges.length && reached.size === nodes.length
    }
    default: return false
  }
}

export function curveAt({ coeff: [a,b,c,d], anchor }: Curve, x: number) {
  const y = (u: number) => ((a*u+b)*u+c)*u+d
  const p = anchor ?? x
  // Factor the divided difference: it extends continuously to the derivative at p.
  const slope = a*(x*x+x*p+p*p)+b*(x+p)+c
  return { y, x, p, slope, tangent: x === p, derivative: 3*a*p*p+2*b*p+c }
}

const dot = (a: number[], b: number[]) => a.reduce((sum,n,i) => sum+n*b[i],0)
const cross = ([a,b,c]: number[], [d,e,f]: number[]) => [b*f-c*e,c*d-a*f,a*e-b*d]
const unit = (p: number[]) => p.map(n => n/Math.hypot(...p))
const diff = (a: number[], b: number[]) => a.map((v,i) => v-b[i])
export const extent = (spec: Section) => dot(spec.half,spec.normal.map(Math.abs))

export function cutBox({ half, normal }: Section, t: number) {
  const vertices = Array.from({ length: 8 }, (_,i) => half.map((n,j) => i & (1<<j) ? n : -n))
  const edges = vertices.flatMap((_,i) => [1,2,4].filter(bit => !(i & bit)).map(bit => [i,i+bit]))
  const points: number[][] = []
  for (const [i,j] of edges) {
    const start = vertices[i], delta = diff(vertices[j],start)
    const denom = dot(normal,delta)
    if (!denom) continue // An entire edge in the plane is captured by its incident edges.
    const f = (t-dot(normal,start))/denom
    if (f < 0 || f > 1) continue
    const p = start.map((v,k) => v+delta[k]*f)
    if (!points.some(q => Math.hypot(...diff(p,q)) < 1e-9)) points.push(p)
  }
  const n = unit(normal), u = unit(cross(n, Math.abs(n[2]) < .95 ? [0,0,1] : [0,1,0])), v = cross(n,u)
  const center = n.map((_,k) => points.reduce((sum,p) => sum+p[k],0)/points.length)
  const angle = (p: number[]) => Math.atan2(dot(diff(p,center),v),dot(diff(p,center),u))
  points.sort((p,q) => angle(p)-angle(q))
  const sides = points.map((p,i) => diff(points[(i+1)%points.length],p))
  const lengths = sides.map(s => Math.hypot(...s))
  const angles = sides.map((s,i) => Math.acos(Math.max(-1,Math.min(1,-dot(unit(s),unit(sides[(i+1)%sides.length])))))*180/Math.PI)
  const project = (p: number[]) => [dot(p,u),dot(p,v),dot(p,n)]
  return { vertices: vertices.map(project), edges, polygon: points.map(project), points, lengths, angles }
}

export function pathTrace({ nodes, edges }: Graph) {
  const target = nodes[nodes.length-1]
  const dist: Record<string, number> = Object.fromEntries(nodes.map((n,i) => [n,i ? Infinity : 0]))
  const paths: Record<string, string[]> = { [nodes[0]]: [nodes[0]] }
  const fixed: string[] = []
  const snapshot = (changed: string[]) => ({ dist:{...dist}, paths:{...paths}, fixed:[...fixed], changed })
  const frames = [snapshot([])]
  while (!fixed.includes(target)) {
    const u = nodes.filter(n => !fixed.includes(n)).sort((a,b) => dist[a]-dist[b])[0]
    if (!Number.isFinite(dist[u])) break
    fixed.push(u)
    const changed: string[] = []
    for (const [a,b,w] of edges) {
      const v = u === a ? b : u === b ? a : null
      if (!v || fixed.includes(v) || dist[u]+w >= dist[v]) continue
      dist[v] = dist[u]+w
      paths[v] = [...paths[u],v]
      changed.push(v)
    }
    frames.push(snapshot(changed))
  }
  return frames
}

export function sortTrace({ method, values }: Sort) {
  const ids = values.map((_,i) => i)
  const insert = method === 'insertion'
  const frames = [{ ids:[...ids], pair:[] as number[], swapped:false, sorted:insert ? 1 : 0 }]
  function compare(left: number, sorted: number) {
    const pair = [ids[left],ids[left+1]]
    const swapped = values[pair[0]] > values[pair[1]]
    if (swapped) [ids[left],ids[left+1]] = [pair[1],pair[0]]
    frames.push({ ids:[...ids], pair, swapped, sorted })
    return swapped
  }
  for (let i=1; i<ids.length; i++) {
    if (insert) {
      // After a swap the new element at j may still be smaller than its left neighbour.
      for (let j=i-1; j>=0; j--) if (!compare(j,j)) break
    } else {
      for (let j=0; j<ids.length-i; j++) compare(j,i-1)
    }
    frames[frames.length-1].sorted = insert ? i+1 : i
  }
  frames[frames.length-1].sorted = ids.length
  return frames
}
