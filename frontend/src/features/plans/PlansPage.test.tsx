import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { setApiSessionUser } from '../../services/sessionScope'
import { PlansPage } from './PlansPage'

const mocks = vi.hoisted(() => ({
  listPlans: vi.fn(),
  savePlan: vi.fn(),
}))

vi.mock('../../app/shell/shellStore', () => ({ usePageChrome: () => undefined }))
vi.mock('../../services/planApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/planApi')>()
  return {
    ...actual,
    listPlans: mocks.listPlans,
    savePlan: mocks.savePlan,
  }
})
vi.mock('../../hooks/useOfflineGoalTasks', () => ({
  useOfflineGoalTasks: () => ({ goalTasks: [], updateGoalTask: vi.fn() }),
}))
vi.mock('../../sync/SyncEngine', () => ({
  syncEngine: { syncAll: vi.fn() },
}))
vi.mock('../../ui/MarkdownLiveEditor', async () => {
  const React = await import('react')
  return {
    MarkdownLiveEditor: React.forwardRef(function MockEditor(
      { value }: { value: string },
      ref: React.ForwardedRef<any>,
    ) {
      const [md, setMd] = React.useState(value)
      React.useEffect(() => setMd(value), [value])
      React.useImperativeHandle(ref, () => ({
        setMarkdown: (next: string) => setMd(next),
      }))
      return <pre data-mock-editor="true">{md}</pre>
    }),
  }
})

let host: HTMLDivElement
let root: Root
let client: QueryClient

const settle = () => act(async () => { await new Promise(r => setTimeout(r, 0)) })

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  localStorage.clear()
  setApiSessionUser(12)
  mocks.listPlans.mockReset().mockResolvedValue([
    {
      date: '2026-11-29',
      content: '- [ ] 第一条备忘\n- [ ] 第二条备忘',
      version: 1,
    },
  ])
  mocks.savePlan.mockReset().mockImplementation(async (date: string, content: string, version: number) => ({
    date,
    content,
    version: version + 1,
  }))
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
  setApiSessionUser(null)
})

it('preserves both rapid consecutive memo toggles by reading doc.current()', async () => {
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/plans?date=2026-11-29']}>
          <TooltipProvider>
            <PlansPage />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
  await settle()
  await settle()

  const first = [...host.querySelectorAll<HTMLButtonElement>('button[aria-pressed]')].find(b => b.textContent?.includes('第一条备忘'))!
  const second = [...host.querySelectorAll<HTMLButtonElement>('button[aria-pressed]')].find(b => b.textContent?.includes('第二条备忘'))!
  expect(first.getAttribute('aria-pressed')).toBe('false')
  expect(second.getAttribute('aria-pressed')).toBe('false')

  // Rapid consecutive clicks before React commits the intermediate render
  await act(async () => {
    first.click()
    second.click()
  })
  await settle()

  const updatedFirst = [...host.querySelectorAll<HTMLButtonElement>('button[aria-pressed]')].find(b => b.textContent?.includes('第一条备忘'))!
  const updatedSecond = [...host.querySelectorAll<HTMLButtonElement>('button[aria-pressed]')].find(b => b.textContent?.includes('第二条备忘'))!
  expect(updatedFirst.getAttribute('aria-pressed')).toBe('true')
  expect(updatedSecond.getAttribute('aria-pressed')).toBe('true')
})
