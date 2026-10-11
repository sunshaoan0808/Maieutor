import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { Dialog, Menu } from '../../ui'
import type { OnboardingStatus } from '../../services/systemApi'
import { useOnboardingAutoShow } from './globalBehaviours'
import { useShell } from './shellStore'

const api = vi.hoisted(() => ({
  getOnboardingStatus: vi.fn(),
  dismissOnboarding: vi.fn(),
  checkSystemUpdate: vi.fn(),
}))
const auth = vi.hoisted(() => ({ user: { id: 701 } }))
vi.mock('../../services/systemApi', () => api)
vi.mock('../../stores/authStore', () => ({
  useAuthStore: (selector: (state: typeof auth) => unknown) => selector(auth),
}))

const NEW_USER: OnboardingStatus = {
  has_content: false,
  demo_seeded: false,
  auto_show_seen: false,
  counts: {},
  suggested_next_steps: [],
  stage: 'empty',
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(done => { resolve = done })
  return { promise, resolve }
}

// Exercise the real hook, query observer, shell store, and modal portals.
// Only the asynchronous HTTP boundary is replaced.
function Harness() {
  useOnboardingAutoShow(true)
  const settingsOpen = useShell(state => state.settingsOpen)
  const onboardingOpen = useShell(state => state.onboardingOpen)
  const [localOpen, setLocalOpen] = useState(false)
  return <>
    <button onClick={() => useShell.getState().openSettings('connections')}>Open settings</button>
    <button onClick={() => setLocalOpen(true)}>Open local dialog</button>
    <Menu trigger={<button>Open account menu</button>} items={[
      { key: 'settings', label: 'Account settings', onSelect: () => useShell.getState().openSettings('account') },
    ]} />
    <Dialog open={settingsOpen} onOpenChange={open => !open && useShell.getState().closeSettings()} title="Settings">
      <button>Continue configuring</button>
    </Dialog>
    <Dialog open={onboardingOpen} onOpenChange={useShell.getState().setOnboardingOpen} title="Getting started">
      Onboarding guide
    </Dialog>
    <Dialog open={localOpen} onOpenChange={setLocalOpen} title="Local review">
      <button>Continue reviewing</button>
    </Dialog>
  </>
}

let root: Root
let host: HTMLDivElement
let client: QueryClient
let response: ReturnType<typeof deferred<OnboardingStatus>>

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  localStorage.clear()
  useShell.setState({
    settingsOpen: false, settingsSection: 'appearance', settingsArg: null,
    onboardingOpen: false, commandOpen: false, conflictsOpen: false, mobileNavOpen: false,
  })
  Object.values(api).forEach(fn => fn.mockReset())
  response = deferred<OnboardingStatus>()
  api.getOnboardingStatus.mockReturnValue(response.promise)
  api.dismissOnboarding.mockResolvedValue({ ok: true })
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  vi.unstubAllGlobals()
  useShell.setState({ settingsOpen: false, onboardingOpen: false })
  localStorage.clear()
})

const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })

async function renderPending() {
  await act(async () => root.render(<QueryClientProvider client={client}><Harness /></QueryClientProvider>))
  expect(api.getOnboardingStatus).toHaveBeenCalledTimes(1)
  expect(api.dismissOnboarding).not.toHaveBeenCalled()
}

async function resolveStatus() {
  await act(async () => { response.resolve(NEW_USER); await response.promise })
  await settle()
  await settle()
}

function button(text: string) {
  const target = [...host.querySelectorAll<HTMLButtonElement>('button')].find(el => el.textContent === text)
  expect(target).toBeDefined()
  return target!
}

it('does not steal settings focus when onboarding status arrives after settings was opened', async () => {
  await renderPending()
  await act(async () => button('Open settings').click())
  const settings = document.querySelector<HTMLElement>('[role="dialog"]')!
  expect(settings.textContent).toContain('Settings')
  expect(useShell.getState().settingsSection).toBe('connections')

  await resolveStatus()

  expect(useShell.getState().settingsOpen).toBe(true)
  expect(useShell.getState().onboardingOpen).toBe(false)
  expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(1)
  expect(settings.getAttribute('aria-hidden')).not.toBe('true')
  expect(settings.contains(document.activeElement)).toBe(true)
  expect(api.dismissOnboarding).toHaveBeenCalledTimes(1)

  // Skipping auto-show still permits the explicit guide entry point later.
  await act(async () => {
    useShell.getState().closeSettings()
    useShell.getState().setOnboardingOpen(true)
  })
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Getting started')
})

it('automatically opens onboarding for an idle new user once the pending status resolves', async () => {
  await renderPending()
  expect(document.querySelector('[role="dialog"]')).toBeNull()

  await resolveStatus()

  expect(useShell.getState().onboardingOpen).toBe(true)
  expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(1)
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Getting started')
  expect(api.dismissOnboarding).toHaveBeenCalledTimes(1)
})

it('leaves an actual local dialog open even when no shell dialog flag is set', async () => {
  await renderPending()
  await act(async () => button('Open local dialog').click())
  const localDialog = document.querySelector<HTMLElement>('[role="dialog"]')!
  expect(localDialog.textContent).toContain('Local review')
  expect(useShell.getState().settingsOpen).toBe(false)
  expect(useShell.getState().onboardingOpen).toBe(false)

  await resolveStatus()

  expect(useShell.getState().onboardingOpen).toBe(false)
  expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(1)
  expect(document.querySelector('[role="dialog"]')).toBe(localDialog)
  expect(localDialog.getAttribute('aria-hidden')).not.toBe('true')
  expect(localDialog.contains(document.activeElement)).toBe(true)
  expect(api.dismissOnboarding).toHaveBeenCalledTimes(1)
})

it('opening settings closes an onboarding guide that was already requested', async () => {
  await renderPending()
  await act(async () => useShell.getState().setOnboardingOpen(true))
  expect(useShell.getState().onboardingOpen).toBe(true)
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Getting started')

  await act(async () => useShell.getState().openSettings('connections'))
  expect(useShell.getState().settingsOpen).toBe(true)
  expect(useShell.getState().onboardingOpen).toBe(false)
  expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(1)
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Settings')

  await resolveStatus()
  expect(useShell.getState().onboardingOpen).toBe(false)
  expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(1)
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Settings')
})

it('does not steal focus from an open account menu when onboarding status arrives', async () => {
  await renderPending()
  await act(async () => {
    button('Open account menu').dispatchEvent(new KeyboardEvent('keydown', {
      key: 'ArrowDown', bubbles: true, cancelable: true,
    }))
  })
  await settle()
  const menu = document.querySelector<HTMLElement>('[role="menu"]')!
  expect(menu).not.toBeNull()
  expect(menu.textContent).toContain('Account settings')
  expect(menu.contains(document.activeElement)).toBe(true)
  const focusedItem = document.activeElement
  expect(useShell.getState().settingsOpen).toBe(false)
  expect(useShell.getState().onboardingOpen).toBe(false)

  await resolveStatus()

  expect(useShell.getState().onboardingOpen).toBe(false)
  expect(document.querySelector('[role="dialog"]')).toBeNull()
  expect(document.querySelector('[role="menu"]')).toBe(menu)
  expect(menu.getAttribute('aria-hidden')).not.toBe('true')
  expect(document.activeElement).toBe(focusedItem)
  expect(api.dismissOnboarding).toHaveBeenCalledTimes(1)
})
