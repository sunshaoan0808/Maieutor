import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { beforeEach, afterEach, expect, it } from 'vitest'
import { Sidebar } from './Sidebar'

let host: HTMLDivElement
let root: Root
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['conversations', 'sidebar', 'all', false, ''], {
    pages: [[
      { id: 1, title: '置顶对话', is_pinned: true, is_archived: false, project_id: null, updated_at: '2026-11-14T10:00:00Z' },
      { id: 2, title: '最新对话', is_pinned: false, is_archived: false, project_id: null, updated_at: '2026-11-15T10:00:00Z' },
    ]], pageParams: [0],
  })
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
})

it('renders coach conversations between 教练对话 and 番茄钟', async () => {
  await act(async () => {
    root.render(<MemoryRouter><QueryClientProvider client={client}><TooltipProvider><Sidebar ready={false} /></TooltipProvider></QueryClientProvider></MemoryRouter>)
  })
  const nav = host.querySelector('nav[aria-label="页面"]')
  expect(nav).not.toBeNull()
  const labels = [...nav!.querySelectorAll('button')].map(button => button.textContent?.trim())
  const coach = labels.indexOf('教练对话')
  const first = labels.indexOf('置顶对话')
  const second = labels.indexOf('最新对话')
  const focus = labels.indexOf('番茄钟')
  expect(coach).toBeGreaterThanOrEqual(0)
  expect(first).toBeGreaterThan(coach)
  expect(second).toBeGreaterThan(first)
  expect(focus).toBeGreaterThan(second)
})
