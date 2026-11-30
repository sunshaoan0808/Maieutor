import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import type { ConceptGraph } from '../../services/graphApi'
import type { Insets } from './GraphCanvas'
import { GraphPage } from './GraphPage'
import s from './graph.module.css'

const mocks = vi.hoisted(() => ({ canvas: vi.fn(), compact: true }))
vi.mock('./GraphCanvas', async () => {
  const { forwardRef } = await import('react')
  return { GraphCanvas: forwardRef(function Canvas(props, _ref) {
    mocks.canvas(props)
    return <div data-testid="canvas" />
  }) }
})
vi.mock('./GraphInspector', () => ({
  GRAPH_QUERY_ROOT: ['concepts', 'graph'],
  GraphInspector: () => <aside data-testid="inspector" />,
}))
vi.mock('../../app/shell/shellStore', () => ({ usePageChrome: () => {} }))
vi.mock('../../app/useMediaQuery', () => ({
  useIsCompact: () => mocks.compact,
  usePrefersReducedMotion: () => true,
}))

// These are structural/source contracts, not a substitute for 360px browser layout QA.
const fsModule = 'node:fs'
const { readFileSync } = await import(/* @vite-ignore */ fsModule) as {
  readFileSync(path: string, encoding: 'utf8'): string
}
const css = readFileSync('src/features/graph/graph.module.css', 'utf8')
const data: ConceptGraph = {
  nodes: Array.from({ length: 8 }, (_, i) => ({
    id: i + 1, name: 'AnExtremelyLongUnbrokenEnglishConceptNameThatMustNotCoverGraphControls',
    mastery: 40, mastery_source: 'model', has_evidence: true, confidence: 0.7,
    forgetting_risk: 0.2, review_status: 'confirmed', source: 'material',
    link_counts: {}, degree: 0, material_ids: [], hops: null,
  })),
  edges: [], materials: [], focus_id: null, depth: null, material_id: null,
  total_concepts: 8, truncated: false,
}
let host: HTMLDivElement
let root: Root
let client: QueryClient
let resizeMap: (() => void) | undefined
function canvasProps() {
  return mocks.canvas.mock.lastCall![0] as { insets: Insets; onSelect: (id: number) => void }
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  mocks.compact = true
  mocks.canvas.mockClear()
  localStorage.clear()
  vi.stubGlobal('ResizeObserver', class {
    constructor(private callback: ResizeObserverCallback) {}
    observe(element: HTMLElement) {
      if (element.classList.contains(s.mapArea)) {
        resizeMap = () => this.callback([{ contentRect: { height: 400 } } as ResizeObserverEntry], this as unknown as ResizeObserver)
        resizeMap()
      }
    }
    disconnect() {}
  })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['concepts', 'graph', 'global'], data)
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  client.clear()
  host.remove()
  vi.unstubAllGlobals()
})
function render() {
  act(() => root.render(<QueryClientProvider client={client}><TooltipProvider><MemoryRouter>
    <GraphPage />
  </MemoryRouter></TooltipProvider></QueryClientProvider>))
}

describe('graph flow layout', () => {
  it('keeps search/chips, toolbar and sparse hint in one flow region outside canvas tools', () => {
    render()
    const top = host.querySelector(`.${s.topArea}`)!
    const map = host.querySelector(`.${s.mapArea}`)!
    expect(top.contains(host.querySelector('[aria-label="搜索知识点"]'))).toBe(true)
    expect(top.contains(host.querySelector('[aria-label="星图聚光筛选"]'))).toBe(true)
    expect(top.contains(host.querySelector('[aria-label="视图"]'))).toBe(true)
    expect(top.contains(host.querySelector('[role="status"]'))).toBe(true)
    expect(map.contains(host.querySelector('[aria-label="视图控制"]'))).toBe(true)
    expect(map.contains(top)).toBe(false)
    const weak = host.querySelector<HTMLButtonElement>('button[data-tone="weak"]')!
    expect(weak.textContent).toContain('8')
    expect(weak.disabled).toBe(false)
    expect(css).toMatch(/\.topArea\s*\{[^}]*display: flex;[^}]*flex-wrap: wrap;/)
    expect(css).toMatch(/\.topLeft\s*\{[^}]*position: relative;/)
    expect(css).toMatch(/\.topRight\s*\{[^}]*position: relative;[^}]*flex-wrap: wrap;/)
    expect(css).toMatch(/\.hint\s*\{(?![^}]*position: absolute)[^}]*display: flex;/)
    expect(css).toContain('overflow-wrap: anywhere')
    expect(css).toContain("[role='radio']")
    expect(css).toMatch(/\.topRight > \*\s*\{[^}]*min-width: 0;[^}]*max-width: 100%;/)
  })

  it('uses map-local height for compact inspector insets, not window height', () => {
    render()
    act(() => canvasProps().onSelect(1))
    act(() => resizeMap?.())
    expect(canvasProps().insets.bottom).toBe(216)
    expect(host.querySelector(`.${s.mapArea}`)!.contains(host.querySelector('[data-testid="inspector"]'))).toBe(true)
    expect(host.querySelector('[role="status"]')).toBeNull()
  })
})
