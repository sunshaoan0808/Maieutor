import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AppShell } from './AppShell'
import { useChrome, useShell } from './shellStore'
import { useAuthStore } from '../../stores/authStore'

const backendState = vi.hoisted(() => ({ ready: false }))
vi.mock('../useBackendReady', () => ({ useBackendReady: () => ({ ready: backendState.ready, attempts: 0 }) }))
vi.mock('../routePrefetch', () => ({ prefetchHighFrequencyRoutes: vi.fn() }))
vi.mock('./globalBehaviours', () => ({
  useCoachNudges: () => {}, useOnboardingAutoShow: () => {}, accountAgeDays: () => 10,
}))
vi.mock('./CommandPalette', () => ({ CommandPalette: () => null }))
vi.mock('./RightUtilityRail', () => ({
  RightUtilityRail: ({ ready }: { ready: boolean }) => (
    <aside data-testid="right-utility-rail" data-ready={String(ready)} data-nav-background />
  ),
}))
vi.mock('./BackendWaiting', () => ({ BackendWaiting: () => <button data-testid="backend-waiting">页面操作</button> }))
vi.mock('../../features/notifications/NotificationBell', () => ({ NotificationBell: () => null }))
vi.mock('../../features/aiIssues/AIIssueIndicator', () => ({ AIIssueIndicator: () => null }))
vi.mock('../../features/companion/CoachOrb', () => ({ CoachOrb: () => <button>伙伴</button> }))
vi.mock('../../features/today/DayCompletionFeedback', () => ({ DayCompletionFeedback: () => null }))

let host: HTMLDivElement
let root: Root
let client: QueryClient
let mediaChange: () => void
let width = 1200
const button = (label: string) => document.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!
async function resize(next: number) {
  await act(async () => {
    width = next
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
    mediaChange()
  })
}
async function mount() {
  // Sidebar / RightUtilityRail / CommandPalette are lazy-loaded shells; preload
  // their chunks so assertions observe the mounted shell synchronously.
  await Promise.all([import('./Sidebar'), import('./RightUtilityRail'), import('./CommandPalette')])
  await act(async () => root.render(
    <MemoryRouter><QueryClientProvider client={client}><TooltipProvider>
      <AppShell />
    </TooltipProvider></QueryClientProvider></MemoryRouter>,
  ))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
}
async function open() {
  const trigger = button('打开导航')
  await act(async () => { trigger.focus(); trigger.click() })
  return trigger
}
async function escape(target: Element) {
  await act(async () => { target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })) })
}

beforeEach(() => {
  backendState.ready = false
  window.mnemoxDesktop = {}
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  width = 1200
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
  vi.stubGlobal('matchMedia', () => ({
    get matches() { return width <= 820 },
    addEventListener: (_: string, listener: () => void) => { mediaChange = listener },
    removeEventListener: vi.fn(),
  }))
  useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: false, offlineSession: false })
  useShell.setState({
    sidebarCollapsed: true, coachChatOpen: true, mobileNavOpen: false,
    immersive: false, asideOpen: false, quickNotePinned: false, settingsOpen: false, onboardingOpen: false, conflictsOpen: false,
  })
  useChrome.setState({}, true)
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
  delete window.mnemoxDesktop
  vi.unstubAllGlobals()
})

it('uses expanded mobile navigation without changing the desktop collapsed preference', async () => {
  await mount()
  expect(host.querySelector('[data-sidebar="collapsed"]')).not.toBeNull()
  expect(button('收起对话管理')).toBeNull()
  await resize(820)
  await open()
  expect(host.querySelector('[data-sidebar="collapsed"]')).toBeNull()
  expect(button('收起对话管理')).not.toBeNull()
  expect(useShell.getState().sidebarCollapsed).toBe(true)
  await resize(1200)
  expect(host.querySelector('[data-sidebar="collapsed"]')).not.toBeNull()
  expect(useShell.getState().mobileNavOpen).toBe(false)
  expect(useShell.getState().sidebarCollapsed).toBe(true)
  expect([...host.querySelectorAll<HTMLElement>('[data-nav-background]')].every(el => !el.inert)).toBe(true)
})

it('moves focus inside, explicitly closes or escapes, restores focus and clears background inert', async () => {
  await mount()
  await resize(360)
  const trigger = await open()
  const dialog = host.querySelector('[role="dialog"]')!
  expect(dialog.contains(document.activeElement)).toBe(true)
  expect([...host.querySelectorAll<HTMLElement>('[data-nav-background]')].every(el => el.inert)).toBe(true)
  await act(async () => button('关闭导航').click())
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)) })
  expect(document.activeElement).toBe(trigger)
  expect([...host.querySelectorAll<HTMLElement>('[data-nav-background]')].every(el => !el.inert)).toBe(true)
  await open()
  await escape(button('关闭导航'))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)) })
  expect(useShell.getState().mobileNavOpen).toBe(false)
  expect(document.activeElement).toBe(trigger)
  expect([...host.querySelectorAll<HTMLElement>('[data-nav-background]')].every(el => !el.inert)).toBe(true)
})

it('leaves portal menus interactive and lets their Escape close only the top layer', async () => {
  await mount()
  await resize(640)
  await open()
  await act(async () => {
    const account = button('账户和设置')
    account.focus()
    account.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }))
  })
  const menu = document.querySelector<HTMLElement>('[role="menu"]')!
  expect(menu).not.toBeNull()
  expect(menu.closest('[data-nav-background]')).toBeNull()
  expect(menu.closest('[inert]')).toBeNull()
  expect(menu.textContent).toContain('切换到')
  await escape(menu)
  expect(useShell.getState().mobileNavOpen).toBe(true)
  expect(document.querySelector('[role="menu"]')).toBeNull()
})

it('does not duplicate theme or locale controls in the topbar', async () => {
  await mount()
  const main = host.querySelector('main')!
  expect(main.querySelector('button[aria-label="切换到英文"]')).toBeNull()
  expect(main.querySelector('button[aria-label="切换到深色"]')).toBeNull()
  expect(main.querySelector('button[aria-label="切换到浅色"]')).toBeNull()
})

it('loops Tab and Shift+Tab within the Radix navigation focus scope', async () => {
  await mount()
  await resize(360)
  await open()
  const first = button('启问首页')
  const last = button('设置')
  await act(async () => {
    last.focus()
    last.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }))
  })
  expect(document.activeElement).toBe(first)
  await act(async () => {
    first.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }))
  })
  expect(document.activeElement).toBe(last)
})

it('cleans up inert on unmount, preserving pre-existing inert regions', async () => {
  await mount()
  await resize(640)
  const main = host.querySelector<HTMLElement>('main')!
  main.inert = true
  await open()
  const regions = [...host.querySelectorAll<HTMLElement>('[data-nav-background]')]
  await act(async () => root.render(null))
  expect(main.inert).toBe(true)
  expect(regions.filter(el => el !== main).every(el => !el.inert)).toBe(true)
})

it('renders Outlet with OfflinePill for offline-first routes even when backend is not ready', async () => {
  for (const route of ['/notes', '/goals', '/anki', '/pomodoro', '/plans']) {
    await act(async () => root.render(
      <MemoryRouter initialEntries={[route]}>
        <QueryClientProvider client={client}>
          <TooltipProvider>
            <Routes>
              <Route element={<AppShell />}>
                <Route path="*" element={<div data-testid="offline-outlet">{`outlet:${route}`}</div>} />
              </Route>
            </Routes>
          </TooltipProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    ))
    expect(host.querySelector('[data-testid="offline-outlet"]')?.textContent).toBe(`outlet:${route}`)
    expect(host.querySelector('[data-testid="backend-waiting"]')).toBeNull()
    expect(host.textContent).toContain('离线模式')
  }
})

it('keeps BackendWaiting for backend-dependent routes when backend is not ready', async () => {
  for (const route of ['/', '/today', '/graph', '/materials']) {
    await act(async () => root.render(
      <MemoryRouter initialEntries={[route]}>
        <QueryClientProvider client={client}>
          <TooltipProvider>
            <Routes>
              <Route element={<AppShell />}>
                <Route path="*" element={<div data-testid="online-outlet">{`outlet:${route}`}</div>} />
              </Route>
            </Routes>
          </TooltipProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    ))
    expect(host.querySelector('[data-testid="backend-waiting"]')).not.toBeNull()
    expect(host.querySelector('[data-testid="online-outlet"]')).toBeNull()
  }
})

it('never enters BackendWaiting on Web even if the backend flag is not ready', async () => {
  delete window.mnemoxDesktop
  backendState.ready = false
  await act(async () => root.render(
    <MemoryRouter initialEntries={['/today']}>
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="*" element={<div data-testid="web-outlet">web outlet</div>} />
            </Route>
          </Routes>
        </TooltipProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  ))
  expect(host.querySelector('[data-testid="web-outlet"]')).not.toBeNull()
  expect(host.querySelector('[data-testid="backend-waiting"]')).toBeNull()
})

it('triggers silent offline session revalidation when backend ready transitions from false to true', async () => {
  const revalidate = vi.fn().mockResolvedValue(true)
  const original = useAuthStore.getState().revalidateOfflineSession
  useAuthStore.setState({
    user: { id: 5, username: 'learner', email: 'l@example.com', is_active: true, created_at: '2026-09-01' },
    isAuthenticated: true,
    isLoading: false,
    offlineSession: true,
    revalidateOfflineSession: revalidate,
  })
  const renderShell = () => (
    <MemoryRouter initialEntries={['/notes']}>
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/notes" element={<div data-testid="notes-view">notes</div>} />
            </Route>
          </Routes>
        </TooltipProvider>
      </QueryClientProvider>
    </MemoryRouter>
  )
  try {
    backendState.ready = false
    await act(async () => root.render(renderShell()))
    expect(revalidate).not.toHaveBeenCalled()

    backendState.ready = true
    await act(async () => root.render(renderShell()))
    expect(revalidate).toHaveBeenCalledOnce()
  } finally {
    useAuthStore.setState({ revalidateOfflineSession: original })
  }
})

it('mounts RightUtilityRail on desktop, hides it on mobile/immersive, and reflects pinned quick note on shell', async () => {
  useChrome.setState({ aside: <div>依据内容</div>, asideLabel: '依据' }, true)
  await mount()

  // Desktop: RightUtilityRail is mounted and owns the desktop aside toggle (topbar omits it)
  expect(host.querySelector('[data-testid="right-utility-rail"]')).not.toBeNull()
  expect(host.querySelector('main button[aria-label="依据"]')).toBeNull()

  // Pinning quick note marks the shell layout attribute
  await act(async () => { useShell.getState().setQuickNotePinned(true) })
  expect(host.querySelector('[data-quick-note="pinned"]')).not.toBeNull()

  // Immersive hides the rail and clears pinned shell state
  await act(async () => { useShell.getState().setImmersive(true) })
  expect(host.querySelector('[data-testid="right-utility-rail"]')).toBeNull()
  expect(host.querySelector('[data-quick-note="pinned"]')).toBeNull()
  await act(async () => { useShell.getState().setImmersive(false) })

  // Mobile (<= 820px): rail unmounts and topbar exposes the mobile aside toggle
  await resize(640)
  expect(host.querySelector('[data-testid="right-utility-rail"]')).toBeNull()
  expect(host.querySelector('main button[aria-label="依据"]')).not.toBeNull()
})

it('enters a chrome-free focus shell on a lesson route', async () => {
  backendState.ready = true
  await Promise.all([import('./Sidebar'), import('./RightUtilityRail'), import('./CommandPalette')])
  await act(async () => root.render(
    <MemoryRouter initialEntries={['/lesson/12/101']}>
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/lesson/:goalId/:chapterId" element={<div data-testid="lesson-content">课时正文</div>} />
            </Route>
          </Routes>
        </TooltipProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  ))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })

  expect(host.querySelector('[data-lesson-focus="true"]')).not.toBeNull()
  expect(host.querySelector('[data-testid="right-utility-rail"]')).toBeNull()
  expect(button('打开导航')).toBeNull()
  expect(host.querySelector('[data-testid="lesson-content"]')).not.toBeNull()
})

