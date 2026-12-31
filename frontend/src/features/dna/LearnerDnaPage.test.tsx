import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { useLocaleStore } from '../../i18n'
import type { LearnerDnaResponse } from '../../services/memoryApi'
import { LearnerDnaPage } from './LearnerDnaPage'

const memoryApi = vi.hoisted(() => ({
  getLearnerDna: vi.fn(),
  updateLearnerDna: vi.fn(),
  revertLearnerDna: vi.fn(),
  refreshLearnerDna: vi.fn(),
  exportLearnerDnaSkill: vi.fn(),
}))

vi.mock('../../services/memoryApi', async importOriginal => ({
  ...await importOriginal<typeof import('../../services/memoryApi')>(),
  ...memoryApi,
}))

let root: Root
let host: HTMLDivElement
let client: QueryClient

async function settle() {
  await act(async () => {
    await Promise.resolve()
    await new Promise(resolve => setTimeout(resolve, 0))
  })
}

function findBtn(label: string): HTMLButtonElement {
  const btn = Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(
    b => b.textContent?.includes(label),
  )
  if (!btn) throw new Error(`Button not found: ${label}`)
  return btn
}

const readyPayload: LearnerDnaResponse = {
  ready: true,
  eligible: true,
  turn_count: 14,
  min_turns: 8,
  job_status: 'ready',
  item: {
    memory_id: 99,
    version: 3,
    can_revert: true,
    updated_at: '2026-12-26T06:30:00Z',
    source_turn_count: 14,
    memory_count: 19,
    rendered_prompt: [
      '【学习者认知与沟通 DNA（静默提纯，低于安全/事实/本轮明示要求）】',
      '- 吸收方式：先给大白话立框架，再深挖底层机制。',
      '- 避免表达：生硬说教；只给结论不讲因果',
      '- 呈现偏好（仅讲解时生效，独立复测禁用）：横向对比表',
      '- 近期易卡点：长上下文成本直觉偏差：忽略二次方增长（长上下文工程）；边界混淆（Agent 分层）',
      '- 边界：若学习者本轮提出不同要求，立刻以本轮原话为准。',
    ].join('\n'),
    dna: {
      version: 3,
      absorption_style: '偏好先大白话立框架、再逐层深挖底层机制：先用直白语言讲清核心问题，再借工程类比与实战场景建立锚点。',
      voice_and_boundaries: {
        preferred_tone: '直白、自然对话式，先给直觉解释再补机制细节。',
        avoid: [
          '生硬切换“苏格拉底模式”或机械说教',
          '只给操作结论而不解释底层因果与替代方案',
        ],
        visual_preference: '横向对比表',
      },
      recurring_blind_spots: [
        {
          pattern: '长上下文管理与成本直觉偏差：倾向过早压缩而丢失报错栈',
          scope: '长上下文工程',
          evidence_count: 4,
        },
      ],
      mental_model_shifts: [
        {
          current_habit: '习惯把所有风控维度统一成加权平均分',
          gentle_shift: '先用安全红线一票否决筛掉不可妥协项，再做加权比较',
          scope: '安全风险决策',
        },
      ],
      study_rhythm: '晚间 21:00–23:00',
      honest_limits: ['仅基于近期 14 轮深度对话与测验归纳'],
    },
  },
}

beforeEach(() => {
  vi.clearAllMocks()
  useLocaleStore.setState({ locale: 'zh-CN' })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  })
})

afterEach(async () => {
  await act(async () => { root.unmount() })
  client.clear()
  host.remove()
})

describe('LearnerDnaPage standalone flagship dossier', () => {
  it('shows calm evidence-collection progress without manual distill button when below threshold (Option A)', async () => {
    memoryApi.getLearnerDna.mockResolvedValue({
      ready: false,
      eligible: false,
      turn_count: 3,
      min_turns: 8,
      job_status: 'idle',
      item: null,
    })

    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/dna']}>
          <QueryClientProvider client={client}>
            <TooltipProvider>
              <LearnerDnaPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    expect(host.textContent).toContain('你的学习 DNA 正在成形')
    expect(host.textContent).toContain('3 / 8')
    expect(host.textContent).toContain('去和教练聊聊')
    expect(host.textContent).not.toContain('立即提纯')
    expect(host.textContent).not.toContain('重新提纯')
    expect(host.textContent).not.toContain('导出 SKILL.md')
  })

  it('shows quiet background distilling plate without manual trigger buttons when running', async () => {
    memoryApi.getLearnerDna.mockResolvedValue({
      ready: false,
      eligible: true,
      turn_count: 10,
      min_turns: 8,
      job_status: 'running',
      item: null,
    })

    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/dna']}>
          <QueryClientProvider client={client}>
            <TooltipProvider>
              <LearnerDnaPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    expect(host.textContent).toContain('正在为你生成第一版学习 DNA')
    expect(host.textContent).toContain('后台提纯中…')
    expect(host.textContent).not.toContain('立即提纯')
    expect(host.textContent).not.toContain('重新提纯')
  })

  it('renders full dossier with specimen plate, prompt drawer, blind-spot drill launch, and edit save', async () => {
    memoryApi.getLearnerDna.mockResolvedValue(readyPayload)
    memoryApi.exportLearnerDnaSkill.mockResolvedValue('learning-dna-SKILL.md')
    memoryApi.updateLearnerDna.mockResolvedValue({
      ...readyPayload,
      item: {
        ...readyPayload.item!,
        version: 4,
        dna: {
          ...readyPayload.item!.dna,
          absorption_style: '先事故反例，再进底层原理。',
        },
      },
    })

    let navigatedTarget = ''
    function CoachSpy() {
      navigatedTarget = window.location.pathname
      return <div data-testid="coach-spy">coach</div>
    }

    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/dna']}>
          <QueryClientProvider client={client}>
            <TooltipProvider>
              <Routes>
                <Route path="/dna" element={<LearnerDnaPage />} />
                <Route path="/" element={<CoachSpy />} />
              </Routes>
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    // Hero thesis + obsidian specimen metrics + bento + diagnostic + evolution
    expect(host.textContent).toContain('偏好先大白话立框架、再逐层深挖底层机制')
    expect(host.textContent).toContain('14 轮')
    expect(host.textContent).toContain('2 条')
    expect(host.textContent).toContain('教练避坑红线')
    expect(host.textContent).toContain('近期反复踩坑盲区')
    expect(host.textContent).toContain('出现 4 次')
    expect(host.textContent).toContain('思维模型潜移默化升级')
    expect(host.textContent).toContain('先用安全红线一票否决筛掉不可妥协项，再做加权比较')
    expect(host.textContent).toContain('诚实边界')

    // Open coach prompt drawer — default structured view renders clean blocks & badges
    await act(async () => { findBtn('查看教练看到的真实指令').click() })
    await settle()
    expect(document.body.textContent).toContain('学习者认知与沟通 DNA')
    expect(document.body.textContent).toContain('仅讲解时生效，独立复测禁用')
    expect(document.body.textContent).toContain('教练内置执行护栏')
    expect(document.body.textContent).toContain('长上下文工程')

    // Switch to raw text tab to verify full literal prompt is still inspectable
    await act(async () => { findBtn('原始文本').click() })
    await settle()
    expect(document.body.textContent).toContain('【学习者认知与沟通 DNA')

    // Close drawer via close button and open edit dialog
    const closeDrawer = document.querySelector<HTMLButtonElement>('button[aria-label="关闭"]')
    if (closeDrawer) {
      await act(async () => { closeDrawer.click() })
      await settle()
    }

    await act(async () => { findBtn('微调档案').click() })
    await settle()
    expect(document.body.textContent).toContain('微调我的学习 DNA')
    await act(async () => { findBtn('保存修改').click() })
    await settle()
    expect(memoryApi.updateLearnerDna).toHaveBeenCalledTimes(1)

    // Export SKILL.md
    await act(async () => { findBtn('导出 SKILL.md').click() })
    await settle()
    expect(memoryApi.exportLearnerDnaSkill).toHaveBeenCalledTimes(1)

    // Launch blind-spot coach drill
    await act(async () => { findBtn('针对此盲区向教练练一轮').click() })
    await settle()
    expect(host.querySelector('[data-testid="coach-spy"]')).not.toBeNull()
    expect(navigatedTarget).toBeDefined()
  })
})
