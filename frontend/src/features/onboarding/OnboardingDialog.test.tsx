import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { Simulate } from 'react-dom/test-utils'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, afterEach, it, expect, vi } from 'vitest'
import { OnboardingDialog } from './OnboardingDialog'
import { useShell } from '../../app/shell/shellStore'
import { qk } from '../../app/queryClient'
import { useLocaleStore } from '../../i18n'

vi.mock('../../services/systemApi', () => ({
  getOnboardingStatus: vi.fn().mockResolvedValue({ completed_steps: [], counts: {} }),
  seedDemoWorkspace: vi.fn().mockResolvedValue({ already_seeded: false }),
}))
vi.mock('../../services/outcomeApi', () => ({
  startSamplePractice: vi.fn().mockResolvedValue({ task_id: 42 }),
}))
vi.mock('../../services/aiSettingsApi', () => ({ getAllProviders: vi.fn().mockResolvedValue([]) }))
vi.mock('./ConnectAIPanel', () => ({
  ConnectAIPanel: ({ onConnected }: { onConnected: () => void }) => (
    <button onClick={onConnected}>finish connection</button>
  ),
}))
vi.mock('../../services/coachApi', () => ({
  completeProactivityOnboarding: vi.fn().mockResolvedValue({}),
}))

let host: HTMLDivElement, root: Root, client: QueryClient

function Location() {
  const loc = useLocation()
  return (
    <>
      <output data-pathname>{loc.pathname}</output>
      <output data-location>{loc.search}</output>
    </>
  )
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  useLocaleStore.getState().setLocale('zh-CN')
  useShell.getState().setOnboardingOpen(true)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  useShell.getState().setOnboardingOpen(false)
})

const clickByText = async (text: string) =>
  act(async () => {
    const btn = Array.from(document.querySelectorAll('button')).find(b => b.textContent?.trim() === text)
    if (!btn) throw new Error(`Button not found: ${text}`)
    btn.click()
  })

it('starts with the learner goal and retains the connection screen through the provider refresh', async () => {
  await act(async () =>
    root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <OnboardingDialog />
          <Location />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  )
  expect(document.body.textContent).not.toContain('finish connection')
  const input = document.querySelector<HTMLInputElement>('#onboarding-goal')!
  await act(async () => {
    input.value = 'Prepare for my index interview'
    Simulate.change(input)
  })
  await clickByText('从这个目标开始')
  await act(async () => client.setQueryData(qk.providers, [{ enabled: true, model: 'test', api_key_masked: 'configured' }]))
  expect(document.body.textContent).toContain('finish connection')
  await clickByText('finish connection')
  expect(document.querySelector('[data-location]')?.textContent).toBe('?draft=Prepare%20for%20my%20index%20interview')
  expect(document.body.textContent).not.toContain('线性代数')
})

it('presents a 2-choice start with compact loop strip, omits coach frequency controls, and completes onboarding on leave', async () => {
  const api = await import('../../services/coachApi')
  vi.mocked(api.completeProactivityOnboarding).mockClear()
  await act(async () =>
    root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <OnboardingDialog />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  )
  await act(async () => {
    await new Promise(r => setTimeout(r, 10))
  })

  expect(document.body.textContent).toContain('写下你的学习目标')
  expect(document.body.textContent).toContain('1 分钟体验示例或样题')
  expect(document.body.textContent).toContain('放进资料')
  expect(document.body.textContent).toContain('复盘巩固')
  // Coach frequency settings live in Settings, not in first-run onboarding
  expect(document.body.textContent).not.toContain('改成安静')
  expect(document.body.textContent).not.toContain('每天最多主动找你')

  expect(api.completeProactivityOnboarding).not.toHaveBeenCalled()
  await clickByText('稍后再说')
  expect(api.completeProactivityOnboarding).toHaveBeenCalledTimes(1)
  expect(useShell.getState().onboardingOpen).toBe(false)
})

it('opens the exercise while the reminder preference service is unavailable', async () => {
  const api = await import('../../services/coachApi')
  vi.mocked(api.completeProactivityOnboarding).mockRejectedValueOnce(new Error('offline'))
  await act(async () => root.render(
    <QueryClientProvider client={client}><MemoryRouter><OnboardingDialog /><Location /></MemoryRouter></QueryClientProvider>,
  ))
  await clickByText('试做一道样题')
  expect(useShell.getState().onboardingOpen).toBe(false)
  expect(document.querySelector('[data-pathname]')?.textContent).toBe('/practice/42')
})

it('starts demo workspace or sample practice from Option 2', async () => {
  const systemApi = await import('../../services/systemApi')
  const outcomeApi = await import('../../services/outcomeApi')
  vi.mocked(systemApi.seedDemoWorkspace).mockClear()
  vi.mocked(outcomeApi.startSamplePractice).mockClear()

  await act(async () =>
    root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <OnboardingDialog />
          <Location />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  )

  await clickByText('试做一道样题')
  await act(async () => {
    await new Promise(r => setTimeout(r, 10))
  })
  expect(outcomeApi.startSamplePractice).toHaveBeenCalledTimes(1)
  expect(document.querySelector('[data-pathname]')?.textContent).toBe('/practice/42')

  // Reopen and verify demo seed flow
  await act(async () => useShell.getState().setOnboardingOpen(true))
  await clickByText('用示例数据体验')
  await act(async () => {
    await new Promise(r => setTimeout(r, 10))
  })
  expect(systemApi.seedDemoWorkspace).toHaveBeenCalledTimes(1)
  expect(document.querySelector('[data-pathname]')?.textContent).toBe('/today')
})
