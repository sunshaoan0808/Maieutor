import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { SettingsDialog } from './SettingsDialog'
import { TooltipProvider } from '../../ui'
import { useShell } from '../../app/shell/shellStore'
import type { PromptListResponse } from '../../services/promptApi'

const api = vi.hoisted(() => ({ listPrompts: vi.fn(), updatePrompt: vi.fn(), resetPrompt: vi.fn() }))
vi.mock('../../services/promptApi', () => api)
// Vitest stubs CSS imports by default, including ?raw; load the actual token source here.
vi.mock('../../design/tokens.css?raw', async () => {
  const fsModule = 'node:fs'
  const { readFileSync } = await import(/* @vite-ignore */ fsModule) as {
    readFileSync(path: string, encoding: 'utf8'): string
  }
  return { default: readFileSync('src/design/tokens.css', 'utf8') }
})

let root: Root
let host: HTMLDivElement
let qc: QueryClient
const initial: PromptListResponse = { templates: [
  { mode_key: 'coach', name: '主对话', content: 'original', is_custom: false },
  { mode_key: 'quiz', name: '练习题', content: 'quiz original', is_custom: false },
] }

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.resetAllMocks()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  api.listPrompts.mockResolvedValue(initial)
  api.updatePrompt.mockResolvedValue(true)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  qc.setQueryData(['prompts'], initial)
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  useShell.setState({ settingsOpen: true, settingsSection: 'prompts', settingsArg: null })
})

afterEach(() => {
  act(() => root.unmount())
  qc.clear()
  host.remove()
  useShell.setState({ settingsOpen: false })
  vi.unstubAllGlobals()
})

async function render() {
  await Promise.all([import('./sections/PromptsSection'), import('./sections/AppearanceSection')])
  await act(async () => {
    root.render(<QueryClientProvider client={qc}><TooltipProvider><SettingsDialog /></TooltipProvider></QueryClientProvider>)
  })
  // Resolve the lazy section before interacting with the dialog.
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
}

async function edit(value = 'draft') {
  const input = document.querySelector('textarea')!
  expect(input).toBeTruthy()
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
    input.dispatchEvent(new Event('change', { bubbles: true }))
  })
}

async function click(label: string) {
  const scope = document.querySelector('[role="alertdialog"]') ?? document
  const button = [...scope.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.getAttribute('aria-label') === label || b.textContent?.trim() === label)
  expect(button, `${label}: ${document.body.textContent}`).toBeTruthy()
  await act(async () => { button!.click() })
}

it('guards section switching, preserves the draft on cancel, and leaves only on confirmation', async () => {
  await render()
  expect(document.querySelector('[data-section="prompts"]')?.getAttribute('data-layout')).toBe('wide')
  await edit()
  await click('外观')
  expect(useShell.getState().settingsSection).toBe('prompts')
  expect(document.querySelector('[role="alertdialog"]')).toBeTruthy()
  await click('取消')
  expect(document.querySelector('textarea')?.value).toBe('draft')
  await click('外观')
  await click('放弃并离开')
  expect(useShell.getState().settingsSection).toBe('appearance')
  expect(document.querySelector('[data-section="appearance"]')?.getAttribute('data-layout')).toBe('compact')
})

it('guards the close button and Escape without losing edited text', async () => {
  await render()
  await edit()
  await click('关闭设置')
  expect(useShell.getState().settingsOpen).toBe(true)
  await click('取消')
  await act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
  expect(document.querySelector('[role="alertdialog"]')).toBeTruthy()
  await click('取消')
  expect(document.querySelector('textarea')?.value).toBe('draft')
  await click('关闭设置')
  await click('放弃并离开')
  expect(useShell.getState().settingsOpen).toBe(false)
})

it('guards outside-click dismissal', async () => {
  await render()
  await edit()
  await act(async () => {
    document.body.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, button: 0 }))
    document.body.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, button: 0 }))
    document.body.dispatchEvent(new MouseEvent('click', { bubbles: true, button: 0 }))
    await new Promise(resolve => setTimeout(resolve, 0))
  })
  expect(useShell.getState().settingsOpen).toBe(true)
  expect(document.querySelector('[role="alertdialog"]')).toBeTruthy()
  await click('取消')
  expect(document.querySelector('textarea')?.value).toBe('draft')
})

it('keeps an unsaved draft on query refresh and warns before browser unload', async () => {
  await render()
  await edit()
  await act(async () => {
    qc.setQueryData(['prompts'], { templates: [{ ...initial.templates[0], content: 'server refresh' }, initial.templates[1]] })
  })
  expect(document.querySelector('textarea')?.value).toBe('draft')
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  expect(event.defaultPrevented).toBe(true)
})

it('does not warn when clicking the selected scene, and retains the existing scene-switch guard', async () => {
  await render()
  await edit()
  await click('主对话')
  expect(document.querySelector('[role="alertdialog"]')).toBeNull()
  await click('练习题')
  expect(document.querySelector('[role="alertdialog"]')).toBeTruthy()
  await click('取消')
  expect(document.querySelector('textarea')?.value).toBe('draft')
  await click('练习题')
  await click('放弃并切换')
  expect(document.querySelector('textarea')?.value).toBe('quiz original')
})

it('keeps the guard after failed saves and clears it after a successful explicit save', async () => {
  await render()
  await edit()
  api.updatePrompt.mockResolvedValueOnce(false)
  await click('保存')
  await click('外观')
  expect(document.querySelector('[role="alertdialog"]')).toBeTruthy()
  await click('取消')
  api.listPrompts.mockResolvedValue({ templates: [{ ...initial.templates[0], content: 'draft', is_custom: true }, initial.templates[1]] })
  await click('保存')
  expect(api.updatePrompt).toHaveBeenLastCalledWith('coach', 'draft')
  await click('外观')
  expect(document.querySelector('[role="alertdialog"]')).toBeNull()
  expect(useShell.getState().settingsSection).toBe('appearance')
})

it('clears the guard after undoing changes', async () => {
  await render()
  await edit()
  await click('撤销修改')
  await click('关闭设置')
  expect(useShell.getState().settingsOpen).toBe(false)
})

it('clears a draft after explicitly restoring defaults, even when the returned content is unchanged', async () => {
  qc.setQueryData(['prompts'], { templates: [{ ...initial.templates[0], is_custom: true }, initial.templates[1]] })
  api.resetPrompt.mockResolvedValue(true)
  await render()
  await edit()
  await click('恢复默认')
  await click('恢复默认')
  expect(api.resetPrompt).toHaveBeenCalledWith('coach')
  expect(document.querySelector('textarea')?.value).toBe('original')
  await click('外观')
  expect(useShell.getState().settingsSection).toBe('appearance')
})

it('renders theme previews from the real warm-paper and charcoal tokens', async () => {
  useShell.setState({ settingsSection: 'appearance' })
  await render()
  const previews = [...document.querySelectorAll<HTMLElement>('[role="radio"] > [aria-hidden]')]
  expect(previews).toHaveLength(3)
  expect(previews[0].style.getPropertyValue('--p-canvas')).toBe('#F4F1EA')
  expect(previews[0].style.getPropertyValue('--p-ink')).toBe('#171614')
  expect(previews[1].style.getPropertyValue('--p-canvas')).toBe('#131210')
  expect(previews[1].style.getPropertyValue('--p-ink')).toBe('#EEEAE2')
  expect(previews[2].style.getPropertyValue('--p-canvas')).toContain('#131210')
})

it('opens directly into Appearance without an Overview page or noisy scope badges', async () => {
  useShell.getState().openSettings()
  expect(useShell.getState().settingsSection).toBe('appearance')
  await render()
  const text = document.body.textContent ?? ''
  expect(text).toContain('外观')
  expect(text).not.toContain('激励语录')
  expect(text).not.toContain('概览')
  expect(text).not.toContain('常用设置')
  expect(text).not.toContain('当前账号')
  expect(text).not.toContain('本机偏好即时生效')
})
