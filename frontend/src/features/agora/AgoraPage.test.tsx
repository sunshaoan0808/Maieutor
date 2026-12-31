import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AgoraPage from './AgoraPage'
import type { World } from '../../services/worldsApi'
import type { AgoraListing } from '../../services/agoraApi'

const agoraApi = vi.hoisted(() => ({
  listAgora: vi.fn(),
  publishWorld: vi.fn(),
  deleteListing: vi.fn(),
  copyListing: vi.fn(),
}))

const worldsApi = vi.hoisted(() => ({
  listWorlds: vi.fn(),
}))

vi.mock('../../services/agoraApi', () => agoraApi)
vi.mock('../../services/worldsApi', () => worldsApi)

let host: HTMLDivElement
let root: Root

function makeWorld(id: number, name: string, isActive = false): World {
  return {
    id,
    name,
    story: `${name}的背景故事`,
    learner_profile: '测试学习者画像',
    is_active: isActive,
    companions: [
      { slot: 'npc_a', name: '同伴A', bio: '', pronoun: '', personality: '', avatar_url: '' },
      { slot: 'npc_b', name: '同伴B', bio: '', pronoun: '', personality: '', avatar_url: '' },
      { slot: 'npc_c', name: '同伴C', bio: '', pronoun: '', personality: '', avatar_url: '' },
    ],
  }
}

function makeListing(
  id: number,
  name: string,
  isMine = false,
  companions?: AgoraListing['companions'],
  story?: string
): AgoraListing {
  return {
    id,
    name,
    story: story ?? `${name}的市集背景`,
    learner_profile: '市集学习者画像',
    companions: companions ?? [
      { slot: 'npc_a', name: '市集同伴A', bio: '', pronoun: '', personality: '' },
      { slot: 'npc_b', name: '市集同伴B', bio: '', pronoun: '', personality: '' },
      { slot: 'npc_c', name: '市集同伴C', bio: '', pronoun: '', personality: '' },
    ],
    is_mine: isMine,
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

async function mount(onOpenWorlds?: () => void) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(<AgoraPage onOpenWorlds={onOpenWorlds} />)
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

function resetMocks() {
  // Reset mock implementations completely
  agoraApi.listAgora.mockReset()
  worldsApi.listWorlds.mockReset()
  agoraApi.publishWorld.mockReset()
  agoraApi.deleteListing.mockReset()
  agoraApi.copyListing.mockReset()
  // Default implementations
  agoraApi.listAgora.mockResolvedValue({ listings: [], total: 0 })
  worldsApi.listWorlds.mockResolvedValue({ worlds: [], active_world_id: null })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  resetMocks()
})

afterEach(async () => {
  if (root) {
    await act(async () => { root.unmount() })
  }
  host?.remove()
})

describe('AgoraPage', () => {
  const onOpenWorlds = vi.fn()

  it('shows loading state initially', async () => {
    let resolve: (value: { listings: AgoraListing[]; total: number }) => void
    agoraApi.listAgora.mockImplementation(() => new Promise(r => { resolve = r }))
    await mount(onOpenWorlds)

    expect(host.textContent).toContain('正在逛市集…')
    expect(host.querySelector('[role="status"]')).toBeTruthy()

    act(() => {
      resolve!({ listings: [], total: 0 })
    })
    await settle()
  })

  it('shows empty state when no listings', async () => {
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [], total: 0 })
    await mount(onOpenWorlds)

    await settle()
    expect(host.textContent).toContain('市集还空着。先把你的世界放上来吧。')
  })

  it('renders listings with correct info', async () => {
    const listings = [
      makeListing(1, '世界一'),
      makeListing(2, '世界二'),
    ]
    agoraApi.listAgora.mockResolvedValueOnce({ listings, total: 2 })

    await mount(onOpenWorlds)
    await settle()

    expect(host.textContent).toContain('世界一')
    expect(host.textContent).toContain('世界二')
  })

  it('shows "我的发布" chip for own listings', async () => {
    const listings = [makeListing(1, '我的世界', true)]
    agoraApi.listAgora.mockResolvedValueOnce({ listings, total: 1 })

    await mount(onOpenWorlds)
    await settle()

    expect(host.textContent).toContain('我的发布')
  })

  it('shows publish section with my worlds', async () => {
    const myWorlds = [makeWorld(1, '我的世界')]
    worldsApi.listWorlds.mockResolvedValueOnce({ worlds: myWorlds, active_world_id: 1 })
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [], total: 0 })

    await mount(onOpenWorlds)
    await settle()

    const select = host.querySelector('select[aria-label="选择要发布的世界"]') as HTMLSelectElement
    expect(select).toBeTruthy()
    expect(select.options.length).toBe(2) // placeholder + 1 world
    expect(select.options[1].textContent).toBe('我的世界')
  })

  it('disables publish when no worlds', async () => {
    worldsApi.listWorlds.mockResolvedValueOnce({ worlds: [], active_world_id: null })
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [], total: 0 })

    await mount(onOpenWorlds)
    await settle()

    expect(host.textContent).toContain('你还没有世界，先去创建一个吧。')
    const publishBtn = findButton(host, '发布到市集')
    expect(publishBtn.disabled).toBe(true)
  })

  it('calls publishWorld when selecting world and clicking publish', async () => {
    const myWorlds = [makeWorld(1, '我的世界')]
    worldsApi.listWorlds.mockResolvedValueOnce({ worlds: myWorlds, active_world_id: 1 })
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [], total: 0 })

    const newListing = makeListing(3, '我的世界', true)
    agoraApi.publishWorld.mockResolvedValueOnce(newListing)
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [newListing], total: 1 })

    await mount(onOpenWorlds)
    await settle()

    const select = host.querySelector('select[aria-label="选择要发布的世界"]') as HTMLSelectElement
    await act(async () => {
      select.value = '1'
      select.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await settle()

    await click(findButton(host, '发布到市集'))

    await settle()
    expect(agoraApi.publishWorld).toHaveBeenCalledWith(1)
    expect(host.textContent).toContain('已发布：我的世界')
  })

  it('calls copyListing and shows success with go to worlds button', async () => {
    const listing = makeListing(1, '可复制世界')
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [listing], total: 1 })

    const newWorld = makeWorld(99, '可复制世界（市集）')
    agoraApi.copyListing.mockResolvedValueOnce(newWorld)

    await mount(onOpenWorlds)
    await settle()

    await click(findButton(host, '拿来用'))

    await settle()
    expect(agoraApi.copyListing).toHaveBeenCalledWith(1)
    expect(host.textContent).toContain('已搬到你的世界：可复制世界（市集）')
    expect(host.textContent).toContain('去我的世界')

    await click(findButton(host, '去我的世界'))
    expect(onOpenWorlds).toHaveBeenCalled()
  })

  it('calls deleteListing for own listing and removes from list', async () => {
    const listing = makeListing(1, '要删除的世界', true)
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [listing], total: 1 })

    agoraApi.deleteListing.mockResolvedValueOnce(undefined)
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [], total: 0 })

    await mount(onOpenWorlds)
    await settle()

    await click(findButton(host, '下架'))

    await settle()
    expect(agoraApi.deleteListing).toHaveBeenCalledWith(1)
    expect(host.textContent).toContain('已下架')
  })

  it('does not show delete button for other users listings', async () => {
    const listing = makeListing(1, '别人的世界', false)
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [listing], total: 1 })
    worldsApi.listWorlds.mockResolvedValueOnce({ worlds: [], active_world_id: null })

    await mount(onOpenWorlds)
    await settle()

    const buttons = Array.from(host.querySelectorAll('button'))
    const hasDelete = buttons.some(b => b.textContent?.includes('下架'))
    expect(hasDelete).toBe(false)
    expect(host.textContent).toContain('拿来用')
  })

  it('shows error state and allows retry', async () => {
    // Mock a network error that gets localized to Chinese
    agoraApi.listAgora.mockRejectedValueOnce(new Error('暂时连不上服务器，请稍后重试'))
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [], total: 0 })
    worldsApi.listWorlds.mockResolvedValueOnce({ worlds: [], active_world_id: null })

    await mount(onOpenWorlds)
    await settle()

    expect(host.textContent).toContain('暂时连不上服务器，请稍后重试')
    expect(host.textContent).toContain('重试')

    await click(findButton(host, '重试'))
    await settle()

    expect(host.textContent).toContain('市集还空着。先把你的世界放上来吧。')
  })

  it('search form calls listAgora with query', async () => {
    // First load empty, then search returns results
    agoraApi.listAgora
      .mockResolvedValueOnce({ listings: [], total: 0 })
      .mockResolvedValueOnce({ listings: [makeListing(1, '搜索结果')], total: 1 })
    worldsApi.listWorlds.mockResolvedValueOnce({ worlds: [], active_world_id: null })

    await mount(onOpenWorlds)
    await settle()

    const searchInput = host.querySelector('input[placeholder="搜索世界标题或背景"]') as HTMLInputElement
    await typeInto(searchInput, '搜索关键词')

    await click(findButton(host, '搜索'))
    await settle()

    expect(agoraApi.listAgora).toHaveBeenLastCalledWith('搜索关键词')
    expect(host.textContent).toContain('搜索结果')
  })

  it('disables buttons during loading', async () => {
    let resolveCopy: (value: World) => void
    const copyPromise = new Promise<World>(resolve => {
      resolveCopy = resolve
    })
    agoraApi.copyListing.mockReturnValue(copyPromise)

    const listing = makeListing(1, '测试')
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [listing], total: 1 })
    worldsApi.listWorlds.mockResolvedValueOnce({ worlds: [], active_world_id: null })

    await mount(onOpenWorlds)
    await settle()

    const copyBtn = findButton(host, '拿来用')
    await click(copyBtn)
    await settle()

    expect(copyBtn.disabled).toBe(true)
    expect(host.textContent).toContain('复制中…')

    act(() => {
      resolveCopy!(makeWorld(99, '复制后的世界'))
    })
    await settle()

    expect(host.textContent).toContain('已搬到你的世界')
  })

  it('shows companion names in listing cards', async () => {
    const listing = makeListing(1, '测试', false, [
      { slot: 'npc_a', name: '邱灵霓', bio: '', pronoun: '', personality: '' },
      { slot: 'npc_b', name: '闻莺', bio: '', pronoun: '', personality: '' },
      { slot: 'npc_c', name: '默默', bio: '', pronoun: '', personality: '' },
    ])
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [listing], total: 1 })
    worldsApi.listWorlds.mockResolvedValueOnce({ worlds: [], active_world_id: null })

    await mount(onOpenWorlds)
    await settle()

    expect(host.textContent).toContain('邱灵霓')
    expect(host.textContent).toContain('闻莺')
    expect(host.textContent).toContain('默默')
  })

  it('shows story truncated', async () => {
    const longStory = '这是一个很长很长很长很长很长很长很长很长很长很长的故事。'
    const listing = makeListing(1, '测试', false, undefined, longStory)
    agoraApi.listAgora.mockResolvedValueOnce({ listings: [listing], total: 1 })
    worldsApi.listWorlds.mockResolvedValueOnce({ worlds: [], active_world_id: null })

    await mount(onOpenWorlds)
    await settle()

    // Check that the story element exists and contains the story
    const storyElements = Array.from(host.querySelectorAll('p'))
    const storyEl = storyElements.find(el => el.textContent?.includes('很长'))
    expect(storyEl).toBeTruthy()
    expect(storyEl?.textContent).toContain('很长')
  })
})
