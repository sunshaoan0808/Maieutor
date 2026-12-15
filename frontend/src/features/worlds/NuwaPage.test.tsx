import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NuwaPage from './NuwaPage'
import { ApiRequestError } from '../../services/apiClient'
import type { World } from '../../services/worldsApi'

const api = vi.hoisted(() => ({
  listWorlds: vi.fn(),
  createWorld: vi.fn(),
  updateWorld: vi.fn(),
  updateCompanion: vi.fn(),
  activateWorld: vi.fn(),
  talkToNuwa: vi.fn(),
}))

vi.mock('../../services/worldsApi', () => api)

let host: HTMLDivElement
let root: Root

function makeWorld(): World {
  return {
    id: 1,
    name: '雅典学园',
    story: '一座会提问的学园',
    learner_profile: '喜欢从对话里学习',
    is_active: true,
    companions: [
      { slot: 'npc_a', name: '邱灵霓', bio: '要求严格', pronoun: '她', personality: '直率' },
      { slot: 'npc_b', name: '苏格拉底', bio: '爱提问', pronoun: '他', personality: '耐心' },
      { slot: 'npc_c', name: '柏拉图', bio: '负责记录', pronoun: '他', personality: '温和' },
    ],
  }
}

async function settle() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await Promise.resolve()
  })
}

async function mount({
  worldId = 1,
  onWorldUpdated,
}: {
  worldId?: number
  onWorldUpdated?: (world: World) => void
} = {}) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(<NuwaPage worldId={worldId} onWorldUpdated={onWorldUpdated} />)
  })
  await settle()
}

async function click(el: HTMLElement) {
  await act(async () => {
    el.click()
  })
  await settle()
}

async function typeInto(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')?.set
    setter?.call(el, value)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

async function keyDown(el: HTMLElement, init: KeyboardEventInit) {
  await act(async () => {
    el.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }))
  })
}

function findButton(scope: ParentNode, text: string): HTMLButtonElement {
  const normalized = text.replace(/\s+/g, '')
  const button = Array.from(scope.querySelectorAll('button'))
    .find(item => (item.textContent ?? '').replace(/\s+/g, '').includes(normalized))
  if (!button) throw new Error(`button not found: ${text}`)
  return button
}

async function openComposer() {
  const openButton = host.querySelector('button[aria-label="打开输入"]') as HTMLButtonElement
  await click(openButton)
  return host.querySelector('textarea') as HTMLTextAreaElement
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  api.listWorlds.mockResolvedValue({ worlds: [makeWorld()], active_world_id: 1 })
})

afterEach(async () => {
  if (root) {
    await act(async () => { root.unmount() })
  }
  host?.remove()
})

describe('NuwaPage', () => {
  it('renders the centered heading and fills a suggestion chip without sending', async () => {
    await mount()

    const heading = host.querySelector('h1') as HTMLElement
    expect((heading.textContent ?? '').replace(/\s+/g, '')).toBe('女娲：')
    expect(host.textContent).toContain('编写世界背景')
    expect(host.textContent).toContain('定义同伴关系')
    expect(host.querySelector('textarea')).toBeNull()

    await click(findButton(host, '重塑同伴性格'))

    expect(api.talkToNuwa).not.toHaveBeenCalled()
    const textarea = host.querySelector('textarea') as HTMLTextAreaElement
    expect(textarea).toBeTruthy()
    expect(textarea.value).toContain('邱灵霓')
    expect(textarea.value).toContain('更严格')
  })

  it('sends with Enter, renders reply with changed fields, and notifies parent', async () => {
    const updatedWorld = makeWorld()
    api.talkToNuwa.mockResolvedValue({
      reply: '已把邱灵霓改得更严格。\n（系统核对：这一轮只修改了 npc_a，其他设定没有变。）',
      changed: ['npc_a'],
      world: updatedWorld,
    })
    const onWorldUpdated = vi.fn()
    await mount({ onWorldUpdated })

    const textarea = await openComposer()
    await typeInto(textarea, '把邱灵霓的性格改得更严格，说话更短')
    await keyDown(textarea, { key: 'Enter' })

    expect(api.talkToNuwa).toHaveBeenCalledWith(1, '把邱灵霓的性格改得更严格，说话更短')
    expect(host.textContent).toContain('已把邱灵霓改得更严格')
    expect(host.textContent).toContain('同伴一')
    expect(onWorldUpdated).toHaveBeenCalledWith(updatedWorld)
    expect((host.querySelector('[data-role="user"]') as HTMLElement).textContent).toContain('把邱灵霓')
    expect((host.querySelector('textarea') as HTMLTextAreaElement).value).toBe('')
  })

  it('does not send on Shift+Enter', async () => {
    await mount()
    const textarea = await openComposer()
    await typeInto(textarea, '第一行')
    await keyDown(textarea, { key: 'Enter', shiftKey: true })
    await settle()

    expect(api.talkToNuwa).not.toHaveBeenCalled()
    expect(textarea.value).toBe('第一行')
  })

  it('shows a retry prompt on failure and retries the same message', async () => {
    api.talkToNuwa
      .mockRejectedValueOnce(new ApiRequestError('网关响应异常'))
      .mockResolvedValueOnce({ reply: '改好了。', changed: ['story'], world: makeWorld() })
    await mount()

    const textarea = await openComposer()
    await typeInto(textarea, '改写世界背景')
    await keyDown(textarea, { key: 'Enter' })

    const alert = host.querySelector('[role="alert"]') as HTMLElement
    expect(alert).toBeTruthy()
    expect(alert.textContent).toContain('网关响应异常')
    expect(alert.textContent).toContain('重试')
    expect(host.querySelectorAll('[data-role="user"]')).toHaveLength(1)

    await click(findButton(alert, '重试'))

    expect(api.talkToNuwa).toHaveBeenCalledTimes(2)
    expect(api.talkToNuwa).toHaveBeenNthCalledWith(2, 1, '改写世界背景')
    expect(host.textContent).toContain('改好了。')
    expect(host.textContent).toContain('世界背景')
    expect(host.querySelector('[role="alert"]')).toBeNull()
    expect(host.querySelectorAll('[data-role="user"]')).toHaveLength(1)
  })

  it('disables sending while a reply is pending', async () => {
    let resolveReply: ((value: unknown) => void) | undefined
    api.talkToNuwa.mockImplementation(() => new Promise(resolve => { resolveReply = resolve }))
    await mount()

    const textarea = await openComposer()
    await typeInto(textarea, '把世界背景写得再细一点')
    const sendButton = host.querySelector('button[aria-label="发送"]') as HTMLButtonElement
    expect(sendButton.disabled).toBe(false)

    await click(sendButton)

    const pendingSend = host.querySelector('button[aria-label="发送"]') as HTMLButtonElement
    expect(pendingSend.disabled).toBe(true)
    expect(pendingSend.textContent).toContain('正在修改')
    expect(host.querySelector('[data-pending="true"]')).toBeTruthy()

    await act(async () => {
      resolveReply?.({ reply: '好。', changed: [], world: makeWorld() })
    })
    await settle()

    expect(host.textContent).toContain('好。')
  })

  it('disables sending when there is no world', async () => {
    api.listWorlds.mockResolvedValue({ worlds: [], active_world_id: null })
    await mount()

    expect(host.textContent).toContain('还没有可修改的世界')
    const textarea = await openComposer()
    const sendButton = host.querySelector('button[aria-label="发送"]') as HTMLButtonElement
    expect(textarea.disabled).toBe(true)
    expect(sendButton.disabled).toBe(true)
    expect(api.talkToNuwa).not.toHaveBeenCalled()
  })

  it('treats a non-positive worldId as missing without fetching worlds', async () => {
    await mount({ worldId: 0 })

    expect(api.listWorlds).not.toHaveBeenCalled()
    expect(host.textContent).toContain('还没有可修改的世界')
  })
})
