import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useBackendReady } from './useBackendReady'

let latest: { ready: boolean; attempts: number } | null = null

function Harness() {
  latest = useBackendReady()
  return null
}

let host: HTMLDivElement
let root: Root

async function mountHook() {
  await act(async () => {
    root.render(<Harness />)
  })
}

describe('useBackendReady', () => {
  beforeEach(() => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    latest = null
    delete window.mnemoxDesktop
    host = document.createElement('div')
    document.body.append(host)
    root = createRoot(host)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    host.remove()
    delete window.mnemoxDesktop
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('returns ready synchronously on Web and never polls /health', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true }) as Response)
    vi.stubGlobal('fetch', fetchMock)

    await mountHook()

    expect(latest).toEqual({ ready: true, attempts: 0 })
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('still polls /health in the desktop shell', async () => {
    window.mnemoxDesktop = {}
    let finish!: (res: Response) => void
    const fetchMock = vi.fn(() => new Promise<Response>(resolve => { finish = resolve }))
    vi.stubGlobal('fetch', fetchMock)

    await mountHook()
    expect(latest?.ready).toBe(false)
    expect(fetchMock).toHaveBeenCalledWith('/health', { cache: 'no-store' })

    await act(async () => { finish({ ok: true } as Response) })
    await vi.waitFor(() => expect(latest?.ready).toBe(true))
  })
})
