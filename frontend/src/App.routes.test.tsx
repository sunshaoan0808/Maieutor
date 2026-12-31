import { act, Suspense } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AgentRouteGate, KnowledgeLabRouteGate } from './App'

vi.mock('./features/agent/AgentPage', () => ({
  AgentPage: () => <div data-testid="agent-page">Agent Workbench</div>,
}))

vi.mock('./features/knowledgeLab/KnowledgeLabPage', () => ({
  KnowledgeLabPage: () => <div data-testid="knowledge-lab-page">Knowledge Lab</div>,
}))

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

async function renderAt(entry: string) {
  await act(async () => {
    root.render(
      <MemoryRouter key={entry} initialEntries={[entry]}>
        <Suspense fallback={<div>loading</div>}>
          <Routes>
            <Route path="/today" element={<div data-testid="today-page">Today</div>} />
            <Route path="/graph" element={<div data-testid="graph-page">Graph</div>} />
            <Route path="/agent" element={<AgentRouteGate />} />
            <Route path="/knowledge-lab" element={<KnowledgeLabRouteGate />} />
          </Routes>
        </Suspense>
      </MemoryRouter>,
    )
  })
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 0))
  })
}

it('redirects /agent to /today by default and preserves ?dev=1 escape hatch', async () => {
  await renderAt('/agent')
  expect(host.querySelector('[data-testid="today-page"]')).not.toBeNull()
  expect(host.querySelector('[data-testid="agent-page"]')).toBeNull()

  await renderAt('/agent?dev=1')
  expect(host.querySelector('[data-testid="agent-page"]')).not.toBeNull()
})

it('redirects /knowledge-lab to /graph by default and preserves ?dev=1 escape hatch', async () => {
  await renderAt('/knowledge-lab')
  expect(host.querySelector('[data-testid="graph-page"]')).not.toBeNull()
  expect(host.querySelector('[data-testid="knowledge-lab-page"]')).toBeNull()

  await renderAt('/knowledge-lab?dev=1')
  expect(host.querySelector('[data-testid="knowledge-lab-page"]')).not.toBeNull()
})
