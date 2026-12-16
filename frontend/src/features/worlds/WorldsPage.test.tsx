import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import WorldsPage from './WorldsPage'
import type { World } from '../../services/worldsApi'

const api = vi.hoisted(() => ({
  listWorlds: vi.fn(),
  createWorld: vi.fn(),
  updateWorld: vi.fn(),
  updateCompanion: vi.fn(),
  activateWorld: vi.fn(),
  talkToNuwa: vi.fn(),
}))

const imageApi = vi.hoisted(() => ({
  uploadImageStrict: vi.fn(),
}))

const profilesApi = vi.hoisted(() => ({
  listProfiles: vi.fn(),
  createProfile: vi.fn(),
  updateProfile: vi.fn(),
  activateProfile: vi.fn(),
}))

vi.mock('../../services/worldsApi', () => api)
vi.mock('../../services/imageApi', () => imageApi)
vi.mock('../../services/profilesApi', () => profilesApi)

let host: HTMLDivElement
let root: Root

function makeWorld(id: number, name: string, isActive = false): World {
  return {
    id,
    name,
    story: `${name}的故事`,
    learner_profile: '喜欢从对话里学习',
    is_active: isActive,
    companions: [
      { slot: 'npc_a', name: '苏格拉底', bio: '爱提问', pronoun: '他', personality: '耐心' },
      { slot: 'npc_b', name: '邱灵霓', bio: '要求严格', pronoun: '她', personality: '直率' },
      { slot: 'npc_c', name: '柏拉图', bio: '负责记录', pronoun: '他', personality: '温和' },
    ],
  }
}

function makeWorldWithAvatar(id: number, name: string, isActive = false): World {
  return {
    id,
    name,
    story: `${name}的故事`,
    learner_profile: '喜欢从对话里学习',
    is_active: isActive,
    companions: [
      { slot: 'npc_a', name: '苏格拉底', bio: '爱提问', pronoun: '他', personality: '耐心', avatar_url: '/api/uploads/images/1/face.png' },
      { slot: 'npc_b', name: '邱灵霓', bio: '要求严格', pronoun: '她', personality: '直率' },
      { slot: 'npc_c', name: '柏拉图', bio: '负责记录', pronoun: '他', personality: '温和' },
    ],
  }
}

async function settle() {
  await act(async () => {
    await Promise.resolve()
  })
  await act(async () => {
    await Promise.resolve()
  })
}

async function mount(onOpenNuwa?: (worldId: number) => void) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(<WorldsPage onOpenNuwa={onOpenNuwa} />)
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

function findButton(scope: ParentNode, text: string): HTMLButtonElement {
  const normalized = text.replace(/\s+/g, '')
  const button = Array.from(scope.querySelectorAll('button'))
    .find(item => (item.textContent ?? '').replace(/\s+/g, '').includes(normalized))
  if (!button) throw new Error(`button not found: ${text}`)
  return button
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  api.listWorlds.mockResolvedValue({
    worlds: [makeWorld(1, '雅典学园', true), makeWorld(2, '罗马广场', false)],
    active_world_id: 1,
  })
  profilesApi.listProfiles.mockResolvedValue({
    profiles: [
      { id: 1, name: '默认档案', gender: 'unspecified', teaching_language: 'zh-CN', is_active: true },
    ],
    active_profile_id: 1,
    max_profiles: 5,
  })
})

afterEach(async () => {
  if (root) {
    await act(async () => { root.unmount() })
  }
  host?.remove()
})

describe('WorldsPage', () => {
  it('shows the current world card with three companions and an activation control', async () => {
    await mount()

    expect(host.textContent).toContain('CURRENT WORLD')
    const hero = host.querySelector('section[aria-label="当前世界"]') as HTMLElement
    expect(hero).toBeTruthy()
    expect(hero.textContent).toContain('雅典学园')
    expect(hero.textContent).toContain('苏格拉底')
    expect(hero.textContent).toContain('邱灵霓')
    expect(hero.textContent).toContain('柏拉图')
    expect(findButton(hero, '已激活').disabled).toBe(true)

    expect(host.textContent).toContain('罗马广场')
    expect(host.querySelectorAll('[data-slot]')).toHaveLength(3)
    expect(host.querySelectorAll('[data-field]')).toHaveLength(12)
    expect(api.listWorlds).toHaveBeenCalledTimes(1)
  })

  it('switches the active world from the list', async () => {
    api.activateWorld.mockResolvedValue(makeWorld(2, '罗马广场', true))
    await mount()

    const row = Array.from(host.querySelectorAll('li'))
      .find(item => item.textContent?.includes('罗马广场')) as HTMLElement
    expect(row).toBeTruthy()
    await click(findButton(row, '切换'))

    expect(api.activateWorld).toHaveBeenCalledWith(2)
    const hero = host.querySelector('section[aria-label="当前世界"]') as HTMLElement
    expect(hero.textContent).toContain('罗马广场')
    expect(findButton(hero, '已激活').disabled).toBe(true)
  })

  it('creates a new world from the name input', async () => {
    api.createWorld.mockResolvedValue(makeWorld(3, '星海学院', false))
    await mount()

    const input = host.querySelector('input[aria-label="新世界的名字"]') as HTMLInputElement
    await typeInto(input, '  星海学院  ')
    const createButton = findButton(host, '新建世界')
    expect(createButton.disabled).toBe(false)
    await click(createButton)

    expect(api.createWorld).toHaveBeenCalledWith('星海学院')
    expect(host.textContent).toContain('星海学院')
    const resetInput = host.querySelector('input[aria-label="新世界的名字"]') as HTMLInputElement
    expect(resetInput.value).toBe('')
  })

  it('saves a companion edit for the selected world', async () => {
    const updated = makeWorld(1, '雅典学园', true)
    updated.companions[0] = {
      ...updated.companions[0],
      name: '苏格拉底二世',
      personality: '更严格',
    }
    api.updateCompanion.mockResolvedValue(updated.companions[0])
    await mount()

    const card = host.querySelector('[data-slot="npc_a"]') as HTMLElement
    const nameInput = card.querySelector('[data-field="name"]') as HTMLInputElement
    const personalityInput = card.querySelector('[data-field="personality"]') as HTMLTextAreaElement
    await typeInto(nameInput, '苏格拉底二世')
    await typeInto(personalityInput, '更严格')
    await click(findButton(card, '保存'))

    expect(api.updateCompanion).toHaveBeenCalledWith(1, 'npc_a', {
      name: '苏格拉底二世',
      bio: '爱提问',
      pronoun: '他',
      personality: '更严格',
    })
    expect(card.textContent).toContain('已保存')
    expect(nameInput.value).toBe('苏格拉底二世')
  })

  it('opens Nuwa with the selected world id', async () => {
    const onOpenNuwa = vi.fn()
    await mount(onOpenNuwa)

    const entry = host.querySelector('button[aria-label="与女娲对话"]') as HTMLButtonElement
    expect(entry.disabled).toBe(false)
    await click(entry)

    expect(onOpenNuwa).toHaveBeenCalledWith(1)
  })

  it('shows an empty state and disables Nuwa entry when there are no worlds', async () => {
    api.listWorlds.mockResolvedValue({ worlds: [], active_world_id: null })
    const onOpenNuwa = vi.fn()
    await mount(onOpenNuwa)

    expect(host.textContent).toContain('还没有世界')
    const entry = host.querySelector('button[aria-label="与女娲对话"]') as HTMLButtonElement
    expect(entry.disabled).toBe(true)
    expect(host.querySelectorAll('[data-slot]')).toHaveLength(0)
    await click(entry)
    expect(onOpenNuwa).not.toHaveBeenCalled()
  })

  // --- companion avatar ---

  it('shows custom avatar image when companion has avatar_url and falls back to initial otherwise', async () => {
    api.listWorlds.mockResolvedValue({
      worlds: [makeWorldWithAvatar(1, '雅典学园', true)],
      active_world_id: 1,
    })
    await mount()

    const cardA = host.querySelector('[data-slot="npc_a"]') as HTMLElement
    const cardB = host.querySelector('[data-slot="npc_b"]') as HTMLElement

    const imgA = cardA.querySelector('img[data-avatar="img"]') as HTMLImageElement
    expect(imgA).toBeTruthy()
    expect(imgA.alt).toBe('苏格拉底头像')
    expect(imgA.src).toContain('/api/uploads/images/1/face.png')

    const initialB = cardB.querySelector('[data-avatar="initial"]')
    expect(initialB).toBeTruthy()
    expect(initialB?.textContent).toBe('邱')
  })

  it('uploads an avatar and patches the companion with raw_url', async () => {
    api.listWorlds.mockResolvedValue({
      worlds: [makeWorld(1, '雅典学园', true)],
      active_world_id: 1,
    })
    imageApi.uploadImageStrict.mockResolvedValue({
      url: '/api/uploads/images/1/avatar.png',
      raw_url: '/api/uploads/images/1/avatar.png',
      filename: 'avatar.png',
      original_name: 'avatar.png',
      markdown: '![avatar](/api/uploads/images/1/avatar.png)',
    })
    const updated = makeWorld(1, '雅典学园', true)
    updated.companions[0] = { ...updated.companions[0], avatar_url: '/api/uploads/images/1/avatar.png' }
    api.updateCompanion.mockResolvedValue(updated.companions[0])

    await mount()

    const cardA = host.querySelector('[data-slot="npc_a"]') as HTMLElement
    const fileInput = cardA.querySelector('input[type="file"]') as HTMLInputElement
    expect(fileInput).toBeTruthy()

    const file = new File(['x'], 'avatar.png', { type: 'image/png' })
    await act(async () => {
      Object.defineProperty(fileInput, 'files', { value: [file] })
      fileInput.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await settle()

    expect(imageApi.uploadImageStrict).toHaveBeenCalledWith(file)
    expect(api.updateCompanion).toHaveBeenCalledWith(1, 'npc_a', {
      avatar_url: '/api/uploads/images/1/avatar.png',
    })
    expect(cardA.querySelector('img[data-avatar="img"]')?.getAttribute('src')).toContain('/api/uploads/images/1/avatar.png')
    expect(fileInput.value).toBe('')
  })

  it('removes avatar with empty string', async () => {
    api.listWorlds.mockResolvedValue({
      worlds: [makeWorldWithAvatar(1, '雅典学园', true)],
      active_world_id: 1,
    })
    const updated = makeWorld(1, '雅典学园', true)
    api.updateCompanion.mockResolvedValue({ ...updated.companions[0], avatar_url: '' })

    await mount()

    const cardA = host.querySelector('[data-slot="npc_a"]') as HTMLElement
    const removeBtn = findButton(cardA, '移除头像')
    await click(removeBtn)

    expect(api.updateCompanion).toHaveBeenCalledWith(1, 'npc_a', { avatar_url: '' })
    await settle()
    expect(cardA.querySelector('img[data-avatar="img"]')).toBeNull()
    expect(cardA.querySelector('[data-avatar="initial"]')?.textContent).toBe('苏')
  })

  it('keeps remove available after avatar image fails to load', async () => {
    api.listWorlds.mockResolvedValue({
      worlds: [makeWorldWithAvatar(1, '雅典学园', true)],
      active_world_id: 1,
    })
    const updated = makeWorld(1, '雅典学园', true)
    api.updateCompanion.mockResolvedValue({ ...updated.companions[0], avatar_url: '' })

    await mount()

    const cardA = host.querySelector('[data-slot="npc_a"]') as HTMLElement
    const img = cardA.querySelector('img[data-avatar="img"]') as HTMLImageElement
    await act(async () => {
      img.dispatchEvent(new Event('error', { bubbles: false }))
    })
    await settle()

    expect(cardA.querySelector('[data-avatar="initial"]')?.textContent).toBe('苏')
    const removeBtn = findButton(cardA, '移除头像')
    await click(removeBtn)
    expect(api.updateCompanion).toHaveBeenCalledWith(1, 'npc_a', { avatar_url: '' })
    await settle()
    expect(cardA.querySelector('img[data-avatar="img"]')).toBeNull()
    expect(cardA.querySelector('[data-avatar="initial"]')?.textContent).toBe('苏')
  })

  it('shows fallback initial when no avatar', async () => {
    api.listWorlds.mockResolvedValue({
      worlds: [makeWorld(1, '雅典学园', true)],
      active_world_id: 1,
    })
    await mount()

    const cardA = host.querySelector('[data-slot="npc_a"]') as HTMLElement
    const imgA = cardA.querySelector('img[data-avatar="img"]')
    expect(imgA).toBeNull()
    const initialA = cardA.querySelector('[data-avatar="initial"]')
    expect(initialA).toBeTruthy()
    expect(initialA?.textContent).toBe('苏')
  })

  it('upload failure shows an accessible error', async () => {
    api.listWorlds.mockResolvedValue({
      worlds: [makeWorld(1, '雅典学园', true)],
      active_world_id: 1,
    })
    imageApi.uploadImageStrict.mockRejectedValue(new Error('upload failed'))

    await mount()

    const cardA = host.querySelector('[data-slot="npc_a"]') as HTMLElement
    const fileInput = cardA.querySelector('input[type="file"]') as HTMLInputElement
    const file = new File(['x'], 'avatar.png', { type: 'image/png' })
    await act(async () => {
      Object.defineProperty(fileInput, 'files', { value: [file] })
      fileInput.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await settle()

    const errorAlert = host.querySelector('[role="alert"]')
    expect(errorAlert).toBeTruthy()
    // jsdom locale defaults to en-US; fallback message passes through
    expect(errorAlert?.textContent).toMatch(/头像上传失败|upload failed/)
    expect(api.updateCompanion).not.toHaveBeenCalled()
  })
})
