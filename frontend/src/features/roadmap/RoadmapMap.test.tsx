import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { RoadmapStage, RoadmapNode } from '../../services/learningRoadmapApi'
import { RoadmapMap } from './RoadmapMap'

const makeNode = (key: string, status: RoadmapNode['status'], due = false) => ({
  key, title: key, status, status_label: status, review_due: due,
  confirmed_prerequisites: key === 'Checkpoint' ? ['Tool Calling'] : [],
  suggested_prerequisites: [], blocked: false,
}) as unknown as RoadmapNode
const stages: RoadmapStage[] = [
  { key:'stage-1',title:'Agent 基础',objective:'学习工具',exit_criteria:'实测',status:'learning',
    nodes:[makeNode('Tool Calling','mastered'),makeNode('Schema','learning')] },
  { key:'stage-2',title:'Agent 工程',objective:'学习状态',exit_criteria:'工程验收',status:'not_started',
    nodes:[makeNode('Checkpoint','not_started',true)] },
]
let host: HTMLDivElement
let root: Root
let onSelect: (nodeKey: string, stageKey: string) => void

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  onSelect = vi.fn()
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})
async function render() {
  await act(async () => root.render(<RoadmapMap stages={stages} selectedKey="Schema" currentKey="Schema" onSelect={onSelect} />))
}

it('renders every node on the fixed-scale vertical map without accordions; shows progress and due status', async () => {
  await render()
  expect(host.querySelectorAll('button[aria-label*="节点，"]')).toHaveLength(3)
  expect(host.querySelectorAll('[aria-expanded]')).toHaveLength(0)
  expect(host.textContent).toContain('Agent 基础')
  expect(host.textContent).toContain('Agent 工程')
  expect(host.querySelector('button[data-due="true"]')?.textContent).toContain('Checkpoint')
  expect(host.querySelectorAll('path[class*="prerequisite"]')).toHaveLength(1)
  expect(host.textContent).toContain('建议学习顺序')
  expect(host.textContent).toContain('已完成路径')
})

it('uses vertical scroll and keyboard navigation without zoom or redundant prev/next buttons', async () => {
  await render()
  expect(host.querySelector('button[aria-label="放大地图"]')).toBeNull()
  expect(host.querySelector('button[aria-label="下一个节点"]')).toBeNull()
  const viewport = host.querySelector<HTMLElement>('[role="region"]')!
  await act(async () => {
    viewport.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
  })
  expect(onSelect).toHaveBeenCalledWith('Checkpoint', 'stage-2')
})

it('renders a calm academic progress ribbon with stage jump pills and route summary', async () => {
  await render()
  expect(host.querySelector('[aria-label="路线进度与阶段导航"]')).toBeTruthy()
  expect(host.querySelector('[role="progressbar"]')?.getAttribute('aria-valuenow')).toBe('33')
  expect(host.querySelector('nav[aria-label="阶段快速跳转"]')).toBeTruthy()
  expect(host.textContent).toContain('五维证据环')
  expect(host.textContent).toContain('已掌握（自测通过） 1/2 节点 · 阶段进行中')
  expect(host.textContent).toContain('已掌握（自测通过） 1 / 3 个节点，其余 2 个待推进')
  expect(host.textContent).toContain('节点需通过独立自测才算已掌握')
  expect(host.textContent).not.toContain('已验证')
  expect(host.textContent).not.toMatch(/通关|初探门径|渐入佳境|融会贯通|圆满收官/)
  const stage2Pill = host.querySelector<HTMLButtonElement>('button[title*="Agent 工程"]')!
  expect(stage2Pill).toBeTruthy()
  await act(async () => stage2Pill.click())
  expect(onSelect).toHaveBeenCalledWith('Checkpoint', 'stage-2')
})

it('aligns nodes and SVG connector paths to a single centered column on narrow viewports (<=700px)', async () => {
  const listeners = new Set<(event: MediaQueryListEvent) => void>()
  let matches = true
  vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
    matches: query === '(max-width: 700px)' ? matches : false,
    media: query,
    onchange: null,
    addEventListener: (_: string, cb: (event: MediaQueryListEvent) => void) => listeners.add(cb),
    removeEventListener: (_: string, cb: (event: MediaQueryListEvent) => void) => listeners.delete(cb),
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => true,
  })))

  await render()
  const nodes = [...host.querySelectorAll<HTMLButtonElement>('button[aria-label*="节点，"]')]
  expect(nodes).toHaveLength(3)
  for (const btn of nodes) {
    expect(btn.style.left).toBe('50%')
  }
  const sequencePaths = [...host.querySelectorAll<SVGPathElement>('path[class*="sequence"]')]
  expect(sequencePaths).toHaveLength(2)
  for (const path of sequencePaths) {
    const d = path.getAttribute('d') ?? ''
    expect(d).toMatch(/^M 350 \d+ C 350 [\d.]+, 350 [\d.]+, 350 \d+$/)
  }

  // Switching back to desktop width restores staggered serpentine coordinates
  matches = false
  await act(async () => {
    for (const cb of listeners) cb({ matches: false } as MediaQueryListEvent)
  })
  const desktopLefts = new Set(nodes.map(btn => btn.style.left))
  expect(desktopLefts.size).toBeGreaterThan(1)
})
