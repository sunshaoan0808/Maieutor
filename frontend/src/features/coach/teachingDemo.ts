import { validScene, type Scene } from './demoScenes.ts'

type Task = [string, number | 'x']
type Flow = Task | ['seq' | 'all', Flow, Flow, ...Flow[]]

export interface DemoSpec {
  v: 1
  label: string
  x: [number, number, number]
  unit: 'ms' | 's' | 'min' | 'h'
  names: [string, string]
  plans: [Flow, Flow]
}

interface DemoBlock {
  kind: 'teaching_demo'
  version: 1
  block_id: string
  spec: DemoSpec | Scene
}

const bounded = (v: unknown) => typeof v === 'number' && Number.isInteger(v) && v >= 1 && v <= 100
const label = (s: unknown, length: number) => typeof s === 'string' && !!s && s.trim() === s && [...s].length <= length
  && !/[<>`\p{C}\p{Zl}\p{Zp}]|:\/\//u.test(s)

function validSpec(raw: unknown): raw is DemoSpec {
  if (!raw || typeof raw !== 'object' || Object.keys(raw).length !== 6) return false
  const { v, label: name, unit, x, names, plans } = raw as Partial<DemoSpec>
  if (v !== 1 || !label(name, 16) || !unit || !['ms', 's', 'min', 'h'].includes(unit)
    || !Array.isArray(x) || x.length !== 3 || !x.every(bounded) || x[0] >= x[1] || x[2] < x[0] || x[2] > x[1]
    || !Array.isArray(names) || names.length !== 2 || names[0] === names[1] || !names.every(s => label(s, 8))
    || !Array.isArray(plans) || plans.length !== 2) return false
  let parallel = 0, tasks = 0, variable = false
  function visit(node: unknown, depth: number): boolean {
    if (depth > 3 || !Array.isArray(node)) return false
    if (node[0] === 'seq' || node[0] === 'all') {
      if (node[0] === 'all' && ++parallel > 1) return false
      return node.length >= 3 && node.length <= (node[0] === 'all' ? 3 : 6)
        && node.slice(1).every(child => visit(child, depth + 1))
    }
    variable ||= node[1] === 'x'
    return node.length === 2 && ++tasks <= 12 && label(node[0], 8) && (bounded(node[1]) || node[1] === 'x')
  }
  return plans.every(plan => visit(plan, 0)) && variable
}

export function readTeachingDemo(blocks: unknown): DemoBlock | null {
  if (!Array.isArray(blocks) || blocks.length !== 1) return null
  const [block] = blocks
  return block?.kind === 'teaching_demo' && block.version === 1 && typeof block.block_id === 'string'
    && /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(block.block_id)
    && (validSpec(block.spec) || validScene(block.spec)) ? block : null
}

export interface Span {
  label: string
  start: number
  end: number
  lane: number
  variable: boolean
  wait?: boolean
}

// One fork per diagram. A sequential continuation starts only once both branches have finished.
export function schedule(plan: Flow, x: number) {
  const spans: Span[] = []
  let fork: { start: number; end: number } | undefined
  function walk(node: Flow, start: number, lane: number): number {
    if (node[0] === 'seq') return (node.slice(1) as Flow[]).reduce((time, child) => walk(child, time, lane), start)
    if (node[0] === 'all') {
      const ends = (node.slice(1) as Flow[]).map((child, index) => walk(child, start, index))
      const end = Math.max(...ends)
      fork = { start, end }
      ends.forEach((time, index) => {
        if (end - time > 1e-8) spans.push({ label: '', start: time, end, lane: index, variable: false, wait: true })
      })
      return end
    }
    const [name, duration] = node as Task
    const end = start + (duration === 'x' ? x : duration)
    spans.push({ label: name, start, end, lane, variable: duration === 'x' })
    return end
  }
  const total = walk(plan, 0, 0)
  return { total, spans, fork }
}

export function expression(plan: Flow, x: number): string {
  if (plan[0] === 'seq' || plan[0] === 'all') {
    const terms = (plan.slice(1) as Flow[]).map(child => expression(child, x))
    return plan[0] === 'all' ? `max(${terms.join(', ')})` : terms.join(' + ')
  }
  return String(plan[1] === 'x' ? x : plan[1])
}
