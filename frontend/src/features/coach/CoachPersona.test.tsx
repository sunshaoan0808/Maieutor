// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { Provider as TooltipProvider } from '@radix-ui/react-tooltip'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { qk } from '../../app/queryClient'
import { useShell } from '../../app/shell/shellStore'
import { getLocale, useLocaleStore } from '../../i18n'
import type { CoachPersona, CoachPreferences } from '../../services/coachApi'
import { CoachPersonaGreeting, CoachPersonaName, CoachPersonaSelector } from './CoachPersona'
import { CoachSection } from '../settings/sections/CoachSection'
import { CoachTurn } from './Turns'

const api = vi.hoisted(() => ({
  getCoachPersonas: vi.fn(),
  getCoachPersonaTemplates: vi.fn(),
  installCoachPersonaTemplate: vi.fn(),
  listPersonaQuotes: vi.fn(),
  addPersonaQuotes: vi.fn(),
  discoverPersonaQuotes: vi.fn(),
  deletePersonaQuote: vi.fn(),
  updateCoachPreferences: vi.fn(),
  getCoachPreferences: vi.fn(),
}))
vi.mock('../../services/coachApi', () => api)
vi.mock('../../services/aiSettingsApi', () => ({getAllProviders: vi.fn().mockResolvedValue([])}))

let root: Root
let host: HTMLDivElement
let client: QueryClient
const preferences: CoachPreferences = {
  persona_id: 'kind-mentor', enabled: true, proactive_enabled: false,
  review_reminder_enabled: true, review_reminder_time: '20:00',
  desktop_notifications_enabled: false, time_zone: 'UTC', time_zone_auto: false,
  max_nudges_per_day: 3, min_minutes_between_nudges: 60, allowed_channels: [], disabled_skill_ids: [],
}
const ids = ['kind-mentor', 'tough-love', 'calm-tutor']
function cards(): CoachPersona[] {
  const names = getLocale() === 'en-US'
    ? ['Kind mentor', 'Tough-love coach', 'Calm tutor'] : ['温和前辈', '毒舌教练', '冷静导师']
  return ids.map((id, index) => ({ id, name: names[index], source: 'preset', intro: 'A short introduction.',
    sample: 'A style example.', greeting: getLocale() === 'en-US' ? 'Where would you like to start today?' : '今天想从哪里开始？',
    active: index === 0, is_default: index === 0 }))
}
const settle = async () => {
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)) })
}
const render = async (child: React.ReactNode) => {
  await act(async () => root.render(
    <QueryClientProvider client={client}><TooltipProvider><MemoryRouter>{child}</MemoryRouter></TooltipProvider></QueryClientProvider>))
  await settle()
}
const radios = () => Array.from(host.querySelectorAll<HTMLButtonElement>('[role="radio"]'))

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  useLocaleStore.getState().setLocale('zh-CN')
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  client.setQueryData(qk.coachPreferences, { ...preferences })
  api.getCoachPersonas.mockImplementation(async () => cards())
  api.getCoachPersonaTemplates.mockResolvedValue([])
  api.listPersonaQuotes.mockResolvedValue([])
  api.getCoachPreferences.mockResolvedValue({ ...preferences })
  api.updateCoachPreferences.mockImplementation(async patch => ({ ...preferences, ...patch }))
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  useLocaleStore.getState().setLocale('zh-CN')
})

describe('immediate persona selection', () => {
  it('selects the default and updates all localized caches and header after success', async () => {
    await render(<><CoachPersonaSelector /><CoachPersonaName /><CoachPersonaGreeting /></>)
    expect(radios()).toHaveLength(3)
    expect(radios()[0].getAttribute('aria-checked')).toBe('true')
    await act(async () => radios()[1].click())
    await settle()
    expect(api.updateCoachPreferences).toHaveBeenCalledWith({ persona_id: 'tough-love' })
    expect(radios()[1].getAttribute('aria-checked')).toBe('true')
    expect(client.getQueryData<CoachPreferences>(qk.coachPreferences)?.persona_id).toBe('tough-love')
    const chip = Array.from(host.querySelectorAll('button')).find(button => button.textContent === '毒舌教练')
    expect(chip).toBeTruthy()
    await act(async () => chip?.click())
    expect(useShell.getState().settingsSection).toBe('coach')
  })

  it('preserves server-computed reminder status when persona PATCH omits it', async () => {
    const actual = {
      ...preferences, today_nudges_sent: 2, today_nudge_cap: 3,
      ai_model_call_cap: 4, next_window_at: '2026-11-12T13:15:00Z',
      study_window_time: '19:45', study_window_default: false,
      windows: [{id:'2026-11-12:1185',time:'19:45',kinds:['study'],scheduled_at:'2026-11-12T13:15:00Z'}],
    }
    client.setQueryData(qk.coachPreferences, actual)
    api.getCoachPreferences.mockResolvedValue(actual)
    await render(<CoachPersonaSelector />)
    await act(async () => radios()[1].click())
    await settle()
    const saved = client.getQueryData<CoachPreferences>(qk.coachPreferences)
    expect(saved?.persona_id).toBe('tough-love')
    expect(saved?.today_nudges_sent).toBe(2)
    expect(saved?.today_nudge_cap).toBe(3)
    expect(saved?.next_window_at).toBe('2026-11-12T13:15:00Z')
    expect(saved?.study_window_time).toBe('19:45')
    expect(saved?.windows).toHaveLength(1)
  })

  it('shows the pending choice, blocks duplicate writes, and rolls back on failure', async () => {
    let finish!: (value: null) => void
    api.updateCoachPreferences.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    await render(<CoachPersonaSelector />)
    await act(async () => radios()[2].click())
    expect(host.querySelector('[aria-busy="true"]')).toBeTruthy()
    expect(radios().every(radio => radio.disabled)).toBe(true)
    expect(radios()[2].getAttribute('aria-checked')).toBe('true')
    await act(async () => radios()[1].click())
    expect(api.updateCoachPreferences).toHaveBeenCalledTimes(1)
    await act(async () => finish(null))
    await settle()
    expect(radios()[0].getAttribute('aria-checked')).toBe('true')
    expect(client.getQueryData<CoachPreferences>(qk.coachPreferences)?.persona_id).toBe('kind-mentor')
    expect(radios().every(radio => !radio.disabled)).toBe(true)
  })

  it('keeps unsaved reminder settings when a persona is selected immediately', async () => {
    await render(<CoachSection />)
    await act(async () => Array.from(host.querySelectorAll('button')).find(button => button.textContent === '更多设置')!.click())
    const limit = host.querySelector<HTMLInputElement>('#c-gap')!
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setter.call(limit, '30')
      limit.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(limit.value).toBe('30')
    await act(async () => radios()[1].click())
    await settle()
    expect(limit.value).toBe('30')
    const save = Array.from(host.querySelectorAll('button')).find(button => button.textContent?.includes('保存教练设置'))!
    await act(async () => save.click())
    await settle()
    expect(api.updateCoachPreferences).toHaveBeenLastCalledWith({ min_minutes_between_nudges: 30 })
  })

  it('has a retry action on a failed list request', async () => {
    api.getCoachPersonas.mockRejectedValueOnce(new Error('offline'))
    await render(<CoachPersonaSelector />)
    expect(host.textContent).toContain('没能读取教练性格')
    const retry = Array.from(host.querySelectorAll('button')).find(button => button.textContent === '重试')!
    await act(async () => retry.click())
    await settle()
    expect(radios()).toHaveLength(3)
  })

  it('renders English labels and a display-only greeting without inventing history', async () => {
    useLocaleStore.getState().setLocale('en-US')
    await render(<><CoachPersonaSelector /><CoachPersonaGreeting /></>)
    expect(host.textContent).toContain('Kind mentor')
    expect(host.querySelector('[role="radiogroup"]')?.getAttribute('aria-label')).toBe('Coach personality')
    expect(host.textContent).toContain('Where would you like to start today?')
    expect(api.updateCoachPreferences).not.toHaveBeenCalled()
  })

  it('isolates template address and orb sync state per card and renders dynamic orb names', async () => {
    api.getCoachPersonaTemplates.mockResolvedValue([
      {
        id: 'tpl-elder',
        work: '《蛊真人》',
        name: '大胡子蛊师',
        intro: '铁血务实的前辈。',
        sample: '今日多走一步。',
        greeting: '开始吧。',
        default_user_address: '方源',
        recommended_orb_name: '大胡子前辈',
        recommended_orb_style: 'bearded-elder',
        quote_count: 12,
        sample_quotes: [],
        installed_persona_id: null,
      },
      {
        id: 'tpl-sage',
        work: '《青莲志》',
        name: '青莲先生',
        intro: '清朗克制的导师。',
        sample: '先理清前提。',
        greeting: '今天从哪一节开始？',
        default_user_address: '同学',
        recommended_orb_name: '青莲灯灵',
        recommended_orb_style: 'ink-orb',
        quote_count: 8,
        sample_quotes: [],
        installed_persona_id: null,
      },
    ])
    api.installCoachPersonaTemplate.mockImplementation(async (templateId: string) => ({
      id: `installed-${templateId}`,
      name: templateId === 'tpl-elder' ? '大胡子蛊师' : '青莲先生',
      orb_style: null,
      orb_name: null,
    }))

    await render(<CoachPersonaSelector />)

    expect(host.textContent).toContain('同步切换大胡子前辈外观')
    expect(host.textContent).toContain('同步切换青莲灯灵外观')

    const elderInput = host.querySelector<HTMLInputElement>('input[aria-label="对你的称呼（大胡子蛊师）"]')!
    const sageInput = host.querySelector<HTMLInputElement>('input[aria-label="对你的称呼（青莲先生）"]')!
    const checkboxes = Array.from(host.querySelectorAll<HTMLButtonElement>('[role="checkbox"]'))
    expect(checkboxes).toHaveLength(2)

    const setValue = (input: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setter.call(input, value)
      input.dispatchEvent(new Event('input', { bubbles: true }))
    }

    await act(async () => {
      setValue(elderInput, '阿源')
      checkboxes[0].click()
    })

    expect(elderInput.value).toBe('阿源')
    expect(sageInput.value).toBe('')
    expect(checkboxes[0].getAttribute('aria-checked')).toBe('false')
    expect(checkboxes[1].getAttribute('aria-checked')).toBe('true')

    await act(async () => {
      setValue(sageInput, '小林')
    })
    expect(elderInput.value).toBe('阿源')
    expect(sageInput.value).toBe('小林')

    const installBtns = Array.from(host.querySelectorAll<HTMLButtonElement>('button')).filter(
      btn => btn.textContent?.includes('一键启用'),
    )
    expect(installBtns).toHaveLength(2)

    await act(async () => { installBtns[1].click() })
    await settle()
    expect(api.installCoachPersonaTemplate).toHaveBeenLastCalledWith('tpl-sage', {
      user_address: '小林',
      activate: true,
      sync_orb: true,
    })

    await act(async () => { installBtns[0].click() })
    await settle()
    expect(api.installCoachPersonaTemplate).toHaveBeenLastCalledWith('tpl-elder', {
      user_address: '阿源',
      activate: true,
      sync_orb: false,
    })
  })
})

it.each(ids)('renders coach replies cleanly without an AI badge for %s', async id => {
  api.getCoachPersonas.mockResolvedValue(cards().map(item => ({ ...item, active: item.id === id })))
  await render(<><CoachPersonaName /><CoachTurn content="先独立回答，再核对。" /></>)
  expect(Array.from(host.querySelectorAll('span')).some(span => span.textContent === 'AI')).toBe(false)
})
