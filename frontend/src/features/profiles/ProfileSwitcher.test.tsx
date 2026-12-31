import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ProfileSwitcher from './ProfileSwitcher'
import type { LearnerProfile } from '../../services/profilesApi'

vi.mock('../../services/profilesApi', () => ({
  listProfiles: vi.fn(),
  createProfile: vi.fn(),
  updateProfile: vi.fn(),
  activateProfile: vi.fn(),
  GENDER_OPTIONS: [
    { value: 'female', label: '女' },
    { value: 'male', label: '男' },
    { value: 'other', label: '其他' },
    { value: 'unspecified', label: '不透露' },
  ],
  LEVEL_OPTIONS: [
    { value: 'unknown', label: '不确定' },
    { value: 'beginner', label: '入门' },
    { value: 'intermediate', label: '进阶' },
    { value: 'advanced', label: '熟练' },
  ],
  LANGUAGE_OPTIONS: [
    { value: 'zh-CN', label: '简体中文' },
    { value: 'en-US', label: 'English' },
    { value: 'ja-JP', label: '日本語' },
    { value: 'ko-KR', label: '한국어' },
    { value: 'fr-FR', label: 'Français' },
    { value: 'de-DE', label: 'Deutsch' },
    { value: 'es-ES', label: 'Español' },
    { value: 'pt-BR', label: 'Português' },
  ],
}))

import * as profilesApi from '../../services/profilesApi'

let host: HTMLDivElement
let root: Root

function makeProfile(id: number, name: string, isActive = false): LearnerProfile {
  return {
    id,
    name,
    gender: 'unspecified',
    teaching_language: 'zh-CN',
    is_active: isActive,
  }
}

async function settle() {
  await act(async () => {
    await Promise.resolve()
  })
}

async function mount(onChanged?: () => void) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(<ProfileSwitcher onChanged={onChanged} />)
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
})

afterEach(async () => {
  if (root) {
    await act(async () => { root.unmount() })
  }
  host?.remove()
})

describe('ProfileSwitcher', () => {
  it('shows loading state then renders profile summary and chips', async () => {
    vi.mocked(profilesApi.listProfiles).mockResolvedValue({
      profiles: [makeProfile(1, '学习者', true), makeProfile(2, '英语君', false)],
      active_profile_id: 1,
      max_profiles: 5,
    })

    await mount()

    expect(host.textContent).toContain('学习档案 1/5')
    expect(host.textContent).toContain('学习者')
    expect(host.textContent).toContain('英语君')
    const chips = host.querySelectorAll('button')
    const chipButtons = Array.from(chips).filter(b => /^[^新编保取重]/.test((b.textContent ?? '').trim()))
    expect(chipButtons.length).toBeGreaterThanOrEqual(2)
    expect(vi.mocked(profilesApi.listProfiles)).toHaveBeenCalledTimes(1)
  })

  it('switches active profile and calls onChanged', async () => {
    const onChanged = vi.fn()
    vi.mocked(profilesApi.listProfiles).mockResolvedValue({
      profiles: [makeProfile(1, '学习者', true), makeProfile(2, '英语君', false)],
      active_profile_id: 1,
      max_profiles: 5,
    })
    vi.mocked(profilesApi.activateProfile).mockResolvedValue({
      profiles: [makeProfile(1, '学习者', false), makeProfile(2, '英语君', true)],
      active_profile_id: 2,
      max_profiles: 5,
    })

    await mount(onChanged)

    const chipRow = host.querySelectorAll('button')
    const englishChip = Array.from(chipRow).find(b => b.textContent?.includes('英语君')) as HTMLButtonElement
    expect(englishChip).toBeTruthy()
    await click(englishChip)

    expect(vi.mocked(profilesApi.activateProfile)).toHaveBeenCalledWith(2)
    expect(onChanged).toHaveBeenCalledTimes(1)
    expect(host.textContent).toContain('学习档案 2/5')
    expect(host.textContent).toContain('英语君')
  })

  it('opens inline create form, saves, and updates state', async () => {
    vi.mocked(profilesApi.listProfiles).mockResolvedValue({
      profiles: [makeProfile(1, '学习者', true)],
      active_profile_id: 1,
      max_profiles: 5,
    })
    vi.mocked(profilesApi.createProfile).mockResolvedValue({
      profiles: [makeProfile(1, '学习者', true), makeProfile(2, '日语酱', false)],
      active_profile_id: 1,
      max_profiles: 5,
    })

    await mount()

    const createBtn = findButton(host, '新档案')
    await click(createBtn)

    const input = host.querySelector('input[id="profile-name"]') as HTMLInputElement
    expect(input).toBeTruthy()
    await typeInto(input, '  日语酱  ')
    const occupation = host.querySelector('input[id="profile-occupation"]') as HTMLInputElement
    await typeInto(occupation, '  工艺工程师  ')
    const level = host.querySelector('select[id="profile-level"]') as HTMLSelectElement
    expect(level).toBeTruthy()
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(level), 'value')?.set
      setter?.call(level, 'intermediate')
      level.dispatchEvent(new Event('change', { bubbles: true }))
    })
    const goal = host.querySelector('input[id="profile-goal"]') as HTMLInputElement
    await typeInto(goal, ' 能独立做寿命预测 ')

    const saveBtn = findButton(host, '保存')
    await click(saveBtn)

    expect(vi.mocked(profilesApi.createProfile)).toHaveBeenCalledWith({
      name: '日语酱',
      gender: 'unspecified',
      teaching_language: 'zh-CN',
      occupation: '工艺工程师',
      knowledge_level: 'intermediate',
      learning_goal: '能独立做寿命预测',
    })
    expect(host.textContent).toContain('日语酱')
    expect(host.textContent).toContain('学习档案 1/5')
  })

  it('disables create button when 5 profiles exist', async () => {
    vi.mocked(profilesApi.listProfiles).mockResolvedValue({
      profiles: [
        makeProfile(1, '一', true),
        makeProfile(2, '二', false),
        makeProfile(3, '三', false),
        makeProfile(4, '四', false),
        makeProfile(5, '五', false),
      ],
      active_profile_id: 1,
      max_profiles: 5,
    })

    await mount()

    const createBtn = findButton(host, '已满 5 个')
    expect(createBtn.disabled).toBe(true)
    expect(createBtn.textContent).toContain('已满 5 个')
  })

  it('opens inline edit form for current profile, saves, and updates state', async () => {
    vi.mocked(profilesApi.listProfiles).mockResolvedValue({
      profiles: [makeProfile(1, '学习者', true), makeProfile(2, '英语君', false)],
      active_profile_id: 1,
      max_profiles: 5,
    })
    vi.mocked(profilesApi.updateProfile).mockResolvedValue({
      profiles: [makeProfile(1, '新名字', true), makeProfile(2, '英语君', false)],
      active_profile_id: 1,
      max_profiles: 5,
    })

    await mount()

    const editBtn = findButton(host, '编辑当前档案')
    await click(editBtn)

    const input = host.querySelector('input[id="profile-name"]') as HTMLInputElement
    await typeInto(input, '  新名字  ')

    const saveBtn = findButton(host, '保存')
    await click(saveBtn)

    expect(vi.mocked(profilesApi.updateProfile)).toHaveBeenCalledWith(1, {
      name: '新名字',
      gender: 'unspecified',
      teaching_language: 'zh-CN',
      occupation: '',
      knowledge_level: 'unknown',
      learning_goal: '',
    })
    expect(host.textContent).toContain('新名字')
  })

  it('validates empty name and shows error', async () => {
    vi.mocked(profilesApi.listProfiles).mockResolvedValue({
      profiles: [makeProfile(1, '学习者', true)],
      active_profile_id: 1,
      max_profiles: 5,
    })

    await mount()

    const createBtn = findButton(host, '新档案')
    await click(createBtn)

    const saveBtn = findButton(host, '保存')
    await click(saveBtn)

    expect(host.querySelector('[role="alert"]')).toBeTruthy()
    expect(host.textContent).toContain('档案名称不能为空')
    expect(vi.mocked(profilesApi.createProfile)).not.toHaveBeenCalled()
  })

  it('shows error alert on API failure and allows retry', async () => {
    vi.mocked(profilesApi.listProfiles)
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({
        profiles: [makeProfile(1, '学习者', true)],
        active_profile_id: 1,
        max_profiles: 5,
      })

    await mount()

    expect(host.textContent).toContain('学习档案加载失败')
    const retryBtn = findButton(host, '重试')
    await click(retryBtn)

    expect(vi.mocked(profilesApi.listProfiles)).toHaveBeenCalledTimes(2)
    expect(host.textContent).toContain('学习档案 1/5')
  })

  it('does not throw on activate failure, shows error', async () => {
    vi.mocked(profilesApi.listProfiles).mockResolvedValue({
      profiles: [makeProfile(1, '学习者', true), makeProfile(2, '英语君', false)],
      active_profile_id: 1,
      max_profiles: 5,
    })
    vi.mocked(profilesApi.activateProfile).mockRejectedValue(new Error('network'))

    await mount()

    const chipRow = host.querySelectorAll('button')
    const englishChip = Array.from(chipRow).find(b => b.textContent?.includes('英语君')) as HTMLButtonElement
    await click(englishChip)

    expect(vi.mocked(profilesApi.activateProfile)).toHaveBeenCalled()
    expect(host.querySelector('[role="alert"]')).toBeTruthy()
    expect(host.textContent).toContain('切换档案失败')
  })
})
