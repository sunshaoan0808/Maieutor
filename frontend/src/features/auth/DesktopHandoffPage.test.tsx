import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DesktopHandoffPage } from './DesktopHandoffPage'
import { isNativeShell, postNative } from '../../lib/nativeBridge'
import { useLocaleStore } from '../../i18n'

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  useLocaleStore.getState().setLocale('zh-CN')
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  delete window.MaieutorNative
  vi.unstubAllGlobals()
})

function renderAt(path: string) {
  return act(async () => {
    root.render(
      <MemoryRouter initialEntries={[path]}>
        <DesktopHandoffPage />
      </MemoryRouter>,
    )
  })
}

describe('DesktopHandoffPage', () => {
  it('shows an expired state when the code is missing', async () => {
    await renderAt('/auth/desktop')
    expect(host.textContent).toContain('链接已失效')
    expect(host.querySelector('a[href^="maieutor-thin://"]')).toBeNull()
  })

  it('builds the deep link from the code query parameter', async () => {
    await renderAt('/auth/desktop?code=abc%20123')
    const link = host.querySelector<HTMLAnchorElement>('a[href^="maieutor-thin://"]')
    expect(link?.getAttribute('href')).toBe('maieutor-thin://signin?code=abc%20123')
    expect(host.textContent).toContain('回到 App')
  })
})

describe('nativeBridge', () => {
  it('stays silent on the web when no bridge is injected', () => {
    expect(postNative('ping')).toBe(false)
    expect(isNativeShell()).toBe(false)
  })

  it('posts a versioned request envelope through the native bridge', () => {
    const postMessage = vi.fn()
    window.MaieutorNative = { postMessage }
    expect(isNativeShell()).toBe(true)
    expect(postNative('hello', { ok: true })).toBe(true)
    expect(postMessage).toHaveBeenCalledTimes(1)
    const payload = JSON.parse(postMessage.mock.calls[0][0] as string)
    expect(payload).toMatchObject({ type: 'hello', ver: 1, data: { ok: true } })
    expect(typeof payload.reqId).toBe('string')
    expect(payload.reqId.length).toBeGreaterThan(0)
  })

  it('drops invalid message types longer than 64 characters', () => {
    const postMessage = vi.fn()
    window.MaieutorNative = { postMessage }
    expect(postNative('x'.repeat(65))).toBe(false)
    expect(postMessage).not.toHaveBeenCalled()
  })
})
