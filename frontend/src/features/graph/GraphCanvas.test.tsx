import { act, createRef } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { GraphBoxIndex, GraphCanvas, type GraphCanvasHandle } from './GraphCanvas'
import { ForceLayout } from './forceLayout'
import type { GraphEdge, GraphNode } from '../../services/graphApi'

const node: GraphNode = {
  id: 1, name: 'Evidence', mastery: 40, mastery_source: 'model', has_evidence: true,
  confidence: 0.7, forgetting_risk: 0.2, review_status: 'confirmed', source: 'material',
  link_counts: {}, degree: 1, material_ids: [], hops: null,
}
let host: HTMLDivElement
let root: Root
let canvas: HTMLCanvasElement
let now: number
let nextId: number
let frames: Map<number, FrameRequestCallback>
let hidden: boolean
const fillRect = vi.fn()
const fillText = vi.fn()
const strokeText = vi.fn()
const measureText = vi.fn((text: string) => ({ width: text.length * 7 }))
const drawImage = vi.fn()
const quadraticCurveTo = vi.fn()
const select = vi.fn()
const capture = new Set<number>()
const captureMethods = ['setPointerCapture', 'hasPointerCapture', 'releasePointerCapture'] as const
const originalCaptureMethods = captureMethods.map(name => Object.getOwnPropertyDescriptor(HTMLCanvasElement.prototype, name))
const handle = createRef<GraphCanvasHandle>()

function render(reducedMotion = true, selectedId: number | null = 1, focusFilter: 'weak' | 'all' = 'all', nodes = [node], edges: GraphEdge[] = []) {
  act(() => root.render(<GraphCanvas ref={handle} nodes={nodes} edges={edges} colorMode="mastery"
    focusFilter={focusFilter} slots={new Map()} selectedId={selectedId} focusId={null}
    insets={{ top: 0, right: 0, bottom: 0, left: 0 }} reducedMotion={reducedMotion}
    onSelect={select} ariaLabel="graph" />))
  canvas = host.querySelector('canvas')!
}
function step(ms = 16) {
  now += ms
  const pending = [...frames.values()]
  frames.clear()
  act(() => pending.forEach(callback => callback(now)))
}
function settle() {
  for (let i = 0; frames.size && i < 500; i++) step()
  expect(frames.size).toBe(0)
}
function pointer(type: string, id: number, x: number, y: number) {
  const event = new MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button: 0 })
  Object.defineProperties(event, { pointerId: { value: id }, pointerType: { value: 'touch' } })
  act(() => canvas.dispatchEvent(event))
}
function labelX() {
  return fillText.mock.calls.filter(call => call[0] === 'Evidence').at(-1)?.[1]
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  now = 100
  nextId = 1
  frames = new Map()
  hidden = false
  capture.clear()
  vi.spyOn(performance, 'now').mockImplementation(() => now)
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden)
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    const id = nextId++
    frames.set(id, callback)
    return id
  })
  vi.stubGlobal('cancelAnimationFrame', (id: number) => frames.delete(id))
  vi.stubGlobal('ResizeObserver', class {
    constructor(private callback: ResizeObserverCallback) {}
    observe() { this.callback([{ contentRect: { width: 800, height: 600 } } as ResizeObserverEntry], this as unknown as ResizeObserver) }
    disconnect() {}
  })
  const context = new Proxy({
    fillRect, fillText, strokeText, measureText, drawImage, quadraticCurveTo,
    getImageData: () => ({ data: [100, 100, 100, 255] }),
    createRadialGradient: () => ({ addColorStop() {} }),
  }, { get: (target, key) => key in target ? target[key as keyof typeof target] : () => {} })
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context as unknown as CanvasRenderingContext2D)
  vi.spyOn(HTMLCanvasElement.prototype, 'getBoundingClientRect').mockReturnValue({ left: 0, top: 0 } as DOMRect)
  Object.assign(HTMLCanvasElement.prototype, {
    setPointerCapture: (id: number) => { capture.add(id) },
    hasPointerCapture: (id: number) => capture.has(id),
    releasePointerCapture: (id: number) => { capture.delete(id) },
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.restoreAllMocks()
  captureMethods.forEach((name, i) => {
    const descriptor = originalCaptureMethods[i]
    if (descriptor) Object.defineProperty(HTMLCanvasElement.prototype, name, descriptor)
    else delete (HTMLCanvasElement.prototype as unknown as Record<string, unknown>)[name]
  })
  vi.unstubAllGlobals()
})

describe('graph gesture lifecycle', () => {
  it('anchors scale and translation at the original midpoint, ignores a third finger, resumes one-finger pan', () => {
    render()
    settle()
    expect(labelX()).toBeCloseTo(400)
    pointer('pointerdown', 1, 300, 300)
    pointer('pointerdown', 2, 500, 300)
    pointer('pointerdown', 3, 700, 500)
    pointer('pointermove', 3, 750, 550)
    step()
    expect(labelX()).toBeCloseTo(400)
    pointer('pointermove', 1, 240, 300)
    pointer('pointermove', 2, 640, 300)
    step()
    expect(labelX()).toBeCloseTo(440)
    pointer('pointerup', 3, 750, 550)
    pointer('pointerup', 2, 640, 300)
    pointer('pointermove', 1, 270, 300)
    step()
    expect(labelX()).toBeCloseTo(470)
    pointer('pointerup', 1, 270, 300)
    expect(select).not.toHaveBeenCalled()
    settle()
    pointer('pointerdown', 4, 470, 300)
    pointer('pointerup', 4, 470, 300)
    expect(select).toHaveBeenCalledWith(1)
  })

  it.each(['pointercancel', 'lostpointercapture', 'blur'])('releases dragged nodes on %s and permits the next selection', event => {
    const end = vi.spyOn(ForceLayout.prototype, 'dragEnd')
    render()
    settle()
    pointer('pointerdown', 1, 400, 300)
    pointer('pointermove', 1, 430, 300)
    if (event === 'blur') act(() => window.dispatchEvent(new Event('blur')))
    else pointer(event, 1, 430, 300)
    expect(end).toHaveBeenCalledWith(1)
    settle()
    act(() => handle.current!.fit())
    settle()
    pointer('pointerdown', 2, 400, 300)
    pointer('pointerup', 2, 400, 300)
    expect(select).toHaveBeenCalledWith(1)
  })

  it.each(['pointercancel', 'lostpointercapture'])('can pan with a remaining finger after pinch %s', event => {
    render()
    settle()
    pointer('pointerdown', 1, 300, 300)
    pointer('pointerdown', 2, 500, 300)
    pointer(event, 2, 500, 300)
    pointer('pointermove', 1, 330, 300)
    step()
    expect(labelX()).toBeCloseTo(430)
    pointer('pointerup', 1, 330, 300)
    expect(select).not.toHaveBeenCalled()
    settle()
  })

  it('rebases a replacement pinch pair without a camera jump when an active finger leaves', () => {
    render()
    settle()
    pointer('pointerdown', 1, 300, 300)
    pointer('pointerdown', 2, 500, 300)
    pointer('pointerdown', 3, 700, 300)
    pointer('pointermove', 1, 280, 300)
    pointer('pointermove', 2, 560, 300)
    step()
    expect(labelX()).toBeCloseTo(420)
    pointer('pointerup', 1, 280, 300)
    pointer('pointermove', 3, 700, 300)
    step()
    expect(labelX()).toBeCloseTo(420)
    pointer('pointermove', 2, 580, 300)
    pointer('pointermove', 3, 720, 300)
    step()
    expect(labelX()).toBeCloseTo(440)
    pointer('pointerup', 2, 580, 300)
    pointer('pointerup', 3, 720, 300)
    settle()
    expect(select).not.toHaveBeenCalled()
  })

  it('does not synchronously warm a pinned drag when reduced motion changes', () => {
    render(false)
    settle()
    pointer('pointerdown', 1, 400, 300)
    pointer('pointermove', 1, 430, 300)
    const warm = vi.spyOn(ForceLayout.prototype, 'warm')
    render(true)
    expect(warm).not.toHaveBeenCalled()
    pointer('pointercancel', 1, 430, 300)
    settle()
  })
})

describe('graph drawing work bounds (real ForceLayout, instrumented canvas)', () => {
  it.each([
    { reduced: true, selected: 1 }, { reduced: false, selected: 1 },
    { reduced: true, selected: null }, { reduced: false, selected: null },
  ])('stops selected/weak drawing ($reduced, $selected), reuses grid and label layout', ({ reduced, selected }) => {
    render(reduced, selected, 'weak')
    settle()
    const gridWork = fillRect.mock.calls.length
    const measures = measureText.mock.calls.length
    const paints = drawImage.mock.calls.length
    const labels = strokeText.mock.calls.length
    const collision = vi.spyOn(GraphBoxIndex.prototype, 'hits')
    expect(labels).toBeGreaterThan(0)
    step(5000)
    expect(drawImage).toHaveBeenCalledTimes(paints)
    // Imperative repaint without a camera change exercises cached geometry.
    act(() => handle.current!.zoomBy(1))
    settle()
    expect(fillRect).toHaveBeenCalledTimes(gridWork)
    expect(measureText).toHaveBeenCalledTimes(measures)
    expect(collision).not.toHaveBeenCalled()
  })

  it('cancels hidden-page drawing and resumes after visibility returns', () => {
    render(false, 1, 'weak')
    step()
    hidden = true
    act(() => document.dispatchEvent(new Event('visibilitychange')))
    expect(frames.size).toBe(0)
    const paints = drawImage.mock.calls.length
    act(() => handle.current!.zoomBy(1.2))
    step(3000)
    expect(drawImage).toHaveBeenCalledTimes(paints)
    hidden = false
    act(() => document.dispatchEvent(new Event('visibilitychange')))
    settle()
    expect(drawImage.mock.calls.length).toBeGreaterThan(paints)
  })

  it('broad-phase collision work stays local at the 600-node API boundary', () => {
    const index = new GraphBoxIndex()
    for (let id = 0; id < 600; id++) {
      const x = (id % 30) * 32
      const y = Math.floor(id / 30) * 32
      index.add([x - 5, y - 5, x + 5, y + 5, id])
    }
    for (let id = 0; id < 220; id++) {
      const x = (id % 30) * 32
      const y = Math.floor(id / 30) * 32
      index.hits([x - 20, y + 8, x + 20, y + 24, id])
    }
    expect(index.checks).toBeLessThan(220 * 20)
    expect(index.hits([-10, -10, 10, 10, 999])).toBe(true)
  })

  it('draws the 600-node/599-edge boundary with a bounded label budget and no idle redraw', () => {
    const nodes = Array.from({ length: 600 }, (_, i) => ({ ...node, id: i + 1, name: `Evidence ${i + 1}` }))
    const edges: GraphEdge[] = nodes.slice(1).map(n => ({
      id: n.id, from: n.id - 1, to: n.id, type: 'prerequisite_of',
      review_status: 'confirmed', source: 'material', confidence: 0.7,
    }))
    const collision = vi.spyOn(GraphBoxIndex.prototype, 'hits')
    render(true, null, 'weak', nodes, edges)
    settle()
    expect(quadraticCurveTo.mock.calls.length).toBeGreaterThanOrEqual(599)
    expect(strokeText.mock.calls.length).toBeLessThanOrEqual(220)
    expect(collision.mock.calls.length).toBeLessThanOrEqual(440)
    render(true, 600, 'weak', nodes, edges)
    settle()
    expect(fillText.mock.calls.some(call => call[0] === 'Evidence 600')).toBe(true)
    const paints = drawImage.mock.calls.length
    step(10000)
    expect(drawImage).toHaveBeenCalledTimes(paints)
  })
})
