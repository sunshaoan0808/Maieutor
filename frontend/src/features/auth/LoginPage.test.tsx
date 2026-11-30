import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { LoginPage } from './LoginPage'
import { useLocaleStore } from '../../i18n'

vi.mock('../../app/useSourceCodeUrl', () => ({
  useSourceCodeUrl: () => null,
  usePublicConfig: () => ({ isSuccess: true, data: { registration_mode: 'open' } }),
}))
vi.mock('../../services/desktopAuth', () => ({
  isDesktopAuthAvailable: () => false,
  getSavedLogin: vi.fn(),
  clearSavedLogin: vi.fn(),
}))

afterEach(() => {
  vi.unstubAllGlobals()
  useLocaleStore.getState().setLocale('zh-CN')
  localStorage.removeItem('mx_locale')
})

it('switches both ways without remounting or losing the login draft', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class {
    observe() {}
    unobserve() {}
    disconnect() {}
  })
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const beforeUnload = vi.fn()
  window.addEventListener('beforeunload', beforeUnload)
  try {
    await act(async () => root.render(<MemoryRouter><LoginPage /></MemoryRouter>))
    await act(async () => {
      host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
    expect(host.textContent).toContain('请输入用户名')
    const username = host.querySelector<HTMLInputElement>('input[name="username"]')!
    const password = host.querySelector<HTMLInputElement>('input[name="password"]')!
    await act(async () => {
      const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setValue.call(username, '我的草稿 Today')
      username.dispatchEvent(new Event('input', { bubbles: true }))
      setValue.call(password, 'draft-password')
      password.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const toggle = host.querySelector<HTMLButtonElement>('button[aria-label="切换到英文"]')!
    await act(async () => toggle.click())
    expect(host.textContent).toContain('Welcome back')
    expect(host.textContent).toContain('Enter your username')
    expect(host.textContent).toContain('Enter your password')
    expect(host.querySelector('input[name="username"]')).toBe(username)
    expect(username.value).toBe('我的草稿 Today')
    expect(password.value).toBe('draft-password')
    expect(document.documentElement.lang).toBe('en-US')
    await act(async () => toggle.click())
    expect(host.textContent).toContain('欢迎回来')
    expect(username.value).toBe('我的草稿 Today')
    expect(password.value).toBe('draft-password')
    expect(beforeUnload).not.toHaveBeenCalled()
  } finally {
    window.removeEventListener('beforeunload', beforeUnload)
    await act(async () => root.unmount())
    host.remove()
  }
})
