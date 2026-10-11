import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { toast } from '../ui'
import { NEW_VERSION_TOAST, runningEntry, useNewVersionPrompt } from './useNewVersionPrompt'

let root: Root
let host: HTMLDivElement
let served: string
const page = (entry: string) => `<!doctype html><html><head><script type="module" crossorigin src="${entry}"></script></head><body></body></html>`

function Probe() {
  useNewVersionPrompt()
  return null
}
async function mount() {
  await act(async () => root.render(<Probe />))
}
const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.useFakeTimers()
  document.head.innerHTML = '<script type="module" src="/assets/index-OLD111.js"></script>'
  served = page('/assets/index-OLD111.js')
  vi.stubGlobal('fetch', vi.fn(async () => new Response(served, { status: 200 })))
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount()); host.remove(); document.head.innerHTML = ''
  vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks()
})

it('knows which build this tab runs', () => {
  expect(runningEntry()).toBe('/assets/index-OLD111.js')
})

it('stays quiet while the server still serves the same build', async () => {
  const info = vi.spyOn(toast, 'info')
  await mount()
  await tick(31_000)
  expect(fetch).toHaveBeenCalledWith('/', expect.objectContaining({ cache: 'no-store' }))
  expect(info).not.toHaveBeenCalled()
})

it('offers a refresh once per new build', async () => {
  const info = vi.spyOn(toast, 'info').mockReturnValue(NEW_VERSION_TOAST)
  const reload = vi.fn()
  vi.stubGlobal('location', { ...window.location, reload, origin: window.location.origin })
  served = page('/assets/index-NEW222.js')
  await mount()
  await tick(31_000)
  expect(info).toHaveBeenCalledTimes(1)
  const [title, options] = info.mock.calls[0]
  expect(title).toBe('Mnemox 有新版本')
  expect(options).toMatchObject({ id: NEW_VERSION_TOAST, duration: 0 })
  options!.actions![0].onClick()
  expect(reload).toHaveBeenCalled()

  await tick(5 * 60_000)
  expect(info).toHaveBeenCalledTimes(1) // same new build: not asked again
  served = page('/assets/index-NEWER333.js')
  await tick(5 * 60_000)
  expect(info).toHaveBeenCalledTimes(2)
})

it('does nothing in a build without a hashed entry (dev server)', async () => {
  document.head.innerHTML = '<script type="module" src="/src/main.tsx"></script>'
  await mount()
  await tick(6 * 60_000)
  expect(fetch).not.toHaveBeenCalled()
})

it('ignores an unreachable server', async () => {
  const info = vi.spyOn(toast, 'info')
  vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('offline') }))
  await mount()
  await tick(31_000)
  expect(info).not.toHaveBeenCalled()
})
