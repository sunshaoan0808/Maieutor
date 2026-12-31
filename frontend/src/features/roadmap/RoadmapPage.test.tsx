import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useLocaleStore } from '../../i18n'
import { RoadmapPage, findRoadmapNode, resolveRoadmapNodeActionPath } from './RoadmapPage'
import type { LearningRoadmap, RoadmapNode } from '../../services/learningRoadmapApi'

vi.mock('../../app/shell/shellStore', () => ({ usePageChrome: () => undefined }))
vi.mock('./RoadmapCanvas', () => ({
  RoadmapCanvas: ({ initialImport, initialDraftId }: { initialImport?: string; initialDraftId?: number | null }) => (
    <div data-mock-canvas="true" data-import={initialImport ?? ''} data-draft={initialDraftId ?? ''}>
      路线规划画布
    </div>
  ),
}))

const aiNode: RoadmapNode = {
  key: 'tool-calling', title: 'Tool Calling / Schema 校验',
  status: 'needs_diagnosis', status_label: '待诊断', required: true,
  why: '模型选择工具不等于应用授权执行工具',
  status_reason: '没有足够个人证据，待诊断不代表不会。',
  assessment_criteria: '**L3**：独立写最小 Tool Calling 循环与权限测试',
  action: { label: '去做诊断', path: '/' },
  suggested_prerequisites: ['llm-api'], confirmed_prerequisites: [],
  blocked: false, dependency_warning: false, review_due: false,
  concept_ids: [],
  dimensions: {
    design: { label: '需求与设计', direct_count: 0 },
    principle: { label: '原理解释', direct_count: 0 },
    code_reading: { label: '读代码', direct_count: 0 },
    debugging: { label: '排错与验证', direct_count: 0 },
    independent_implementation: { label: '独立实现', direct_count: 0 },
  },
  evidence: [], evidence_counts: { direct: 0, indirect_or_manual: 0, independent_high_confidence: 0 },
  task_count: 0,
}
const englishNode: RoadmapNode = {
  ...aiNode, key: 'english-grammar', title: '基础句型与语法',
  why: '建立可复用的造句结构',
}

const common = {
  read_only: true as const,
  template_version: '2026-11-14-v1',
  generated_at: '2026-11-14T00:00:00Z',
  goal: null,
  goal_options: [
    { id: 3, title: 'AI 应用开发', direction_key: 'ai_application' },
    { id: 4, title: '英语听说', direction_key: 'english' },
  ],
  limitations: ['目标标题不是掌握度证据'],
}

const ai: LearningRoadmap = {
  ...common,
  direction: {
    key: 'ai_application', title: 'AI 应用开发 / Agent / RAG',
    kind: 'curated_pilot', is_preview: true, reason: '只读候选，无自动任务',
  },
  stages: [{key:'agent',title:'Agent Runtime',objective:'做工具调用',exit_criteria:'有独立测试',
    status:'needs_diagnosis',nodes:[aiNode]}],
  summary: { required_total:1,mastered:0,with_direct_evidence:0,
    current_stage_key:'agent',next_node_key:'tool-calling',
    mastered_definition:'2 日独立证据',progress_denominator:'必修节点'},
}
const en: LearningRoadmap = {
  ...ai,
  direction: {key:'english',title:'英语学习与表达',kind:'curated_pilot',
    is_preview:true,reason:'只读候选'},
  stages: [{key:'english-core',title:'理解与表达',objective:'读写句型',exit_criteria:'独立造句',
    status:'needs_diagnosis',nodes:[englishNode]}],
  summary: {...ai.summary,current_stage_key:'english-core',next_node_key:'english-grammar'},
}
const proven: LearningRoadmap = {
  ...ai,
  stages: [{...ai.stages[0], nodes: [{...aiNode,status:'mastered',
    status_label:'已掌握',status_reason:'有独立复测证据',
    review_due:true,
    evidence_counts:{ direct:2, indirect_or_manual:0, independent_high_confidence:2 },
    evidence:[{
      id:1,category:'direct',kind:'application',dimension:'debugging',
      score:0.95,reliability:0.96,source_type:'practice_event',
      source_id:'301',source_event_id:301,observed_at:'2026-11-10T12:00:00',
      independent:true,hint_free:true,provenance:'existing_learner_evidence',
    }],
  }]}],
  summary:{...ai.summary,mastered:1,with_direct_evidence:1,next_node_key:null},
}

let masteryMapOverride: { materials: Array<Record<string, unknown>>; weak_points: unknown[] } = { materials: [], weak_points: [] }

vi.mock('@tanstack/react-query', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/learningApi') extends never ? never : typeof import('@tanstack/react-query')>()
  return {
    ...actual,
    useQuery: ({ queryKey }: { queryKey: unknown[] }) => {
      if (queryKey[0] === 'learning-roadmap') {
        const key = queryKey[2]
        return {
          data: key === 'goal:4' ? en :
            key === 'goal:3' ? proven : key === 'goal:5'
              ? { ...ai, goal: null, goal_options: [] } : ai,
          isLoading: false, isError: false, refetch: vi.fn(),
        }
      }
      if (queryKey[0] === 'learner' && queryKey[1] === 'concepts') {
        return { data: [], isLoading: false, isError: false, refetch: vi.fn() }
      }
      if (queryKey[0] === 'learner' && queryKey[1] === 'recommendations') {
        return { data: { items: [] }, isLoading: false, isError: false, refetch: vi.fn() }
      }
      return {
        data: masteryMapOverride,
        isLoading: false, isError: false, refetch: vi.fn(),
      }
    },
  }
})

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  if (!HTMLElement.prototype.hasPointerCapture) HTMLElement.prototype.hasPointerCapture = () => false
  if (!HTMLElement.prototype.releasePointerCapture) HTMLElement.prototype.releasePointerCapture = () => undefined
  if (!HTMLElement.prototype.scrollIntoView) HTMLElement.prototype.scrollIntoView = () => undefined
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  document.querySelectorAll('[data-radix-portal]').forEach(node => node.remove())
  host.remove()
  vi.unstubAllGlobals()
})
async function render(url = '/roadmap') {
  await act(async () => root.render(
    <MemoryRouter initialEntries={[url]}>
      <RoadmapPage />
    </MemoryRouter>
  ))
}
async function click(label: string) {
  const button = [...host.querySelectorAll('button')].find(b => b.textContent?.includes(label))
  expect(button, `Missing button: ${label}`).toBeTruthy()
  await act(async () => {button!.click()})
}
async function openRoutePicker() {
  const trigger = host.querySelector<HTMLButtonElement>('button[role="combobox"][aria-label="切换目标或方向"]')!
  expect(trigger, 'Missing custom route Select trigger').toBeTruthy()
  await act(async () => {
    trigger.focus()
    trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
  })
}
async function selectOption(label: string) {
  await openRoutePicker()
  const option = [...document.body.querySelectorAll<HTMLElement>('[role="option"]')].find(
    el => el.textContent?.includes(label),
  )
  expect(option, `Missing option: ${label}`).toBeTruthy()
  await act(async () => {
    option!.click()
  })
}

it('shows the same route shell with an honest unknown state and visible next node', async () => {
  await render()
  expect(host.querySelector('select')).toBeNull()
  expect(host.textContent).toContain('AI 应用开发 / Agent / RAG')
  await openRoutePicker()
  const options = [...document.body.querySelectorAll('[role="option"]')].map(item => item.textContent ?? '')
  expect(options.some(t => t.includes('查看 AI 应用开发试点'))).toBe(false)
  expect(options.some(t => t.includes('查看英语学习试点'))).toBe(false)
  await act(async () => {
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
  })
  expect(host.textContent).toContain('Tool Calling / Schema')
  expect(host.textContent).toContain('0/1')
  expect(host.textContent).toContain('待诊断')
  expect(host.textContent).not.toContain('80% 已掌握')
  expect(host.textContent).not.toContain('为什么学')
  expect(host.textContent).not.toContain('当前判断依据')
  expect(host.querySelector('[aria-label="节点详情"]')).toBeTruthy()
})

it('uses the identical page for an English goal but changes nodes', async () => {
  await render()
  await selectOption('英语听说')
  expect(host.textContent).toContain('英语听说')
  expect(host.textContent).toContain('理解与表达')
  expect(host.textContent).toContain('基础句型与语法')
  expect(host.textContent).not.toContain('Tool Calling / Schema 校验')
})

it('ignores obsolete pilot-direction links instead of rendering sample roadmaps', async () => {
  await render('/roadmap?view=english')
  expect(host.textContent).toContain('AI 应用开发 / Agent / RAG')
  await openRoutePicker()
  const options = [...document.body.querySelectorAll('[role="option"]')].map(item => item.textContent ?? '')
  expect(options.some(t => t.includes('查看英语学习试点'))).toBe(false)
  expect(options.some(t => t.includes('查看 AI 应用开发试点'))).toBe(false)
})

it('shows a real empty state without a goal instead of sample nodes', async () => {
  await render('/roadmap?view=goal:5')
  expect(host.textContent).toContain('还没有学习路线')
  expect(host.textContent).toContain('创建学习目标')
  expect(host.textContent).toContain('直接提问')
  expect(host.textContent).not.toContain('Tool Calling / Schema')
})

it('renders a different evidence state for another learner and keeps review due separate', async () => {
  await render('/roadmap?view=goal:3')
  expect(host.textContent).toContain('已掌握')
  expect(host.textContent).toContain('复习到期')
  expect(host.textContent).toContain('记录为独立无提示')
  expect(host.textContent).toContain('这条路线的知识点已经全部掌握')
  expect(host.textContent).not.toContain('查看下一节点')
  expect(host.textContent).not.toContain('已掌握 100%')
})

it('node details give criteria, dimensions and source without writing a task', async () => {
  await render()
  await click('Tool Calling / Schema 校验')
  expect(host.textContent).toContain('掌握情况')
  expect(host.textContent).toContain('需求与设计')
  expect(host.textContent).toContain('完成条件')
  expect(host.textContent).toContain('AI 帮写的代码不算自己掌握')
  const criteria = [...host.querySelectorAll<HTMLDetailsElement>('details')].find(el => el.textContent?.includes('完成条件'))!
  expect(criteria.open).toBe(false)
  expect(criteria.querySelector('strong')?.textContent).toBe('L3')
  expect(criteria.textContent).not.toContain('**L3**')
  await act(async () => criteria.querySelector('summary')!.click())
  expect(criteria.open).toBe(true)
  expect(host.textContent).toContain('带此节点去专注')
  expect(host.textContent).toContain('章节与资料掌握')
  expect(findRoadmapNode(ai, 'missing')?.key).toBe('tool-calling')
})

it('opens the canvas automatically on same-page navigation carrying draft or roadmapOutline state', async () => {
  let nav!: ReturnType<typeof useNavigate>
  function Harness() {
    nav = useNavigate()
    return <RoadmapPage />
  }
  await act(async () => root.render(
    <MemoryRouter initialEntries={['/roadmap']}>
      <Harness />
    </MemoryRouter>,
  ))
  expect(host.querySelector('[data-mock-canvas]')).toBeNull()

  await act(async () => {
    nav('/roadmap?draft=42')
  })
  const canvasByDraft = host.querySelector<HTMLElement>('[data-mock-canvas]')
  expect(canvasByDraft).not.toBeNull()
  expect(canvasByDraft?.dataset.draft).toBe('42')

  await act(async () => {
    nav('/roadmap', { state: { roadmapOutline: '## 阶段一\n- 节点 A' } })
  })
  const canvasByImport = host.querySelector<HTMLElement>('[data-mock-canvas]')
  expect(canvasByImport).not.toBeNull()
  expect(canvasByImport?.dataset.import).toBe('## 阶段一\n- 节点 A')
})

it('shows clear guidance in the 验收方式 tab when no goal is bound instead of blank space', async () => {
  await render('/roadmap')
  await click('管理')
  const outcomeTab = [...document.body.querySelectorAll<HTMLButtonElement>('button[role="tab"]')].find(b => b.textContent?.includes('验收方式'))
  expect(outcomeTab).toBeTruthy()
  await act(async () => {
    outcomeTab!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    outcomeTab!.click()
  })
  const dialog = document.body.querySelector('[role="dialog"]')!
  expect(dialog.textContent).toContain('请先选择或创建学习目标')
  expect(dialog.textContent).toContain('前往学习目标')
  document.querySelectorAll('[data-radix-portal]').forEach(node => node.remove())
})

it('normalizes new and legacy custom roadmap node routes to coach draft while preserving due review', () => {
  const baseNode = {
    key: 'custom_node_1',
    title: '闭包里的变量',
    required: true,
    status: 'needs_diagnosis',
    status_label: '待诊断',
    why: '',
    assessment_criteria: '',
    status_reason: '',
    action: { label: '进入教练学习', path: '/coach' },
    suggested_prerequisites: [],
    confirmed_prerequisites: [],
    blocked: false,
    dependency_warning: false,
    review_due: false,
    concept_ids: [],
    dimensions: {},
    evidence: [],
    task_count: 0,
    evidence_counts: { direct: 0, indirect_or_manual: 0, independent_high_confidence: 0 },
  } as unknown as RoadmapNode

  const legacyPath = resolveRoadmapNodeActionPath(baseNode)
  expect(legacyPath.startsWith('/?draft=')).toBe(true)
  expect(decodeURIComponent(legacyPath)).toContain('闭包里的变量')

  const templatePath = resolveRoadmapNodeActionPath({
    ...baseNode,
    action: { label: '开始学习', path: '/' },
  })
  expect(templatePath.startsWith('/?draft=')).toBe(true)
  expect(decodeURIComponent(templatePath)).toContain('闭包里的变量')

  const legacyQueryPath = resolveRoadmapNodeActionPath({
    ...baseNode,
    action: { label: '进入教练学习', path: '/coach?draft=%E9%97%AD%E5%8C%85' },
  })
  expect(legacyQueryPath).toBe('/?draft=%E9%97%AD%E5%8C%85')

  // Renamed node whose saved snapshot still carries a stale hardcoded study draft self-heals to current title.
  const renamedNode = {
    ...baseNode,
    title: '生成器与迭代器',
    action: {
      label: '进入教练学习',
      path: '/?draft=' + encodeURIComponent('请带我学习「闭包里的变量」'),
    },
  }
  const healedPath = resolveRoadmapNodeActionPath(renamedNode)
  expect(decodeURIComponent(healedPath)).toContain('/?draft=请针对「生成器与迭代器」做一次快速摸底诊断')

  // Switching locale translates the diagnostic prompt while preserving the user's original node title.
  useLocaleStore.getState().setLocale('en-US')
  try {
    const enPath = resolveRoadmapNodeActionPath(renamedNode)
    expect(decodeURIComponent(enPath)).toContain('/?draft=Run a quick diagnostic check on “生成器与迭代器”')
  } finally {
    useLocaleStore.getState().setLocale('zh-CN')
  }

  const practicePath = resolveRoadmapNodeActionPath({
    ...baseNode,
    action: { label: '去做练习', path: '/agent' },
  })
  expect(practicePath).toBe('/agent')

  const duePath = resolveRoadmapNodeActionPath({
    ...baseNode,
    review_due: true,
  })
  expect(duePath).toBe('/review')
})

it('renders custom node action button in English and Chinese and navigates with locale-aware draft', async () => {
  const customNode: RoadmapNode = {
    key: 'custom_node_bilingual',
    title: '生成器与迭代器',
    required: true,
    status: 'needs_diagnosis',
    status_label: '待诊断',
    why: '自定义知识点',
    assessment_criteria: '独立写出生成器函数',
    status_reason: '无独立验收证据',
    action: { label: '进入教练学习', path: '/' },
    suggested_prerequisites: [],
    confirmed_prerequisites: [],
    blocked: false,
    dependency_warning: false,
    review_due: false,
    concept_ids: [],
    dimensions: {},
    evidence: [],
    task_count: 0,
    evidence_counts: { direct: 0, indirect_or_manual: 0, independent_high_confidence: 0 },
  }
  const origStages = ai.stages
  ai.stages = [{ ...origStages[0], nodes: [customNode] }]
  ai.summary = { ...ai.summary, next_node_key: customNode.key }

  function RouteProbe() {
    const loc = useLocation()
    return <div data-testid="roadmap-loc">{loc.pathname + loc.search}</div>
  }

  try {
    useLocaleStore.getState().setLocale('en-US')
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/roadmap']}>
          <RoadmapPage />
          <RouteProbe />
        </MemoryRouter>,
      )
    })
    const enBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('Study with Coach'))
    expect(enBtn).toBeTruthy()
    expect(host.textContent).not.toContain('进入教练学习')
    await act(async () => { enBtn!.click() })
    expect(decodeURIComponent(host.querySelector('[data-testid="roadmap-loc"]')?.textContent ?? ''))
      .toContain('Run a quick diagnostic check on “生成器与迭代器”')

    useLocaleStore.getState().setLocale('zh-CN')
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/roadmap']}>
          <RoadmapPage />
          <RouteProbe />
        </MemoryRouter>,
      )
    })
    const zhBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('进入教练学习'))
    expect(zhBtn).toBeTruthy()
    await act(async () => { zhBtn!.click() })
    expect(decodeURIComponent(host.querySelector('[data-testid="roadmap-loc"]')?.textContent ?? ''))
      .toContain('请针对「生成器与迭代器」做一次快速摸底诊断')
  } finally {
    useLocaleStore.getState().setLocale('zh-CN')
    ai.stages = origStages
  }
})

it('embeds collapsible material mastery accordion with 5-star chapter ratings below the roadmap', async () => {
  masteryMapOverride = {
    materials: [
      {
        material_id: 77,
        material_title: '深入理解 Agent',
        average_mastery: 3.4,
        chapter_count: 1,
        chapters: [
          {
            chapter_id: 701,
            chapter_title: '第 2 章 上下文工程',
            mastery_level: 3,
            band: 'developing',
            mastery_projection: {
              chapter_id: 701,
              estimate: 72,
              confidence: 0.7,
              coverage: 0.8,
              observed_concepts: 4,
              total_concepts: 5,
              recent_missed_concepts: 1,
              source_counts: { quiz: 2, review: 1, application: 1, explanation: 0 },
              model_version: 'v1',
              evidence_insufficient: false,
              reason: 'ok',
              as_of: '2026-12-16T00:00:00Z',
            },
          },
        ],
      },
    ],
    weak_points: [],
  }
  try {
    await render('/roadmap')
    const section = host.querySelector('#roadmap-material-mastery')
    expect(section).toBeTruthy()
    const toggle = section!.querySelector<HTMLButtonElement>('button[aria-expanded]')
    expect(toggle).toBeTruthy()
    expect(toggle!.getAttribute('aria-expanded')).toBe('false')
    expect(section!.textContent).not.toContain('第 2 章 上下文工程')

    await act(async () => { toggle!.click() })
    expect(toggle!.getAttribute('aria-expanded')).toBe('true')
    expect(section!.textContent).toContain('第 2 章 上下文工程')
    expect(section!.querySelectorAll('span[role="img"]').length).toBeGreaterThanOrEqual(2)
  } finally {
    masteryMapOverride = { materials: [], weak_points: [] }
  }
})

it('renders a mobile quick node bar that tracks selection, scrolls to details, and triggers primary action', async () => {
  const secondNode: RoadmapNode = {
    ...aiNode,
    key: 'context-budget',
    title: '上下文预算与压缩',
    status: 'learning',
    status_label: '学习中',
    action: { label: '继续学习', path: '/' },
  }
  const origStages = ai.stages
  ai.stages = [{ ...origStages[0], nodes: [aiNode, secondNode] }]
  const scrollSpy = vi.fn()
  const origScrollIntoView = HTMLElement.prototype.scrollIntoView
  HTMLElement.prototype.scrollIntoView = scrollSpy

  function RouteProbe() {
    const loc = useLocation()
    return <div data-testid="mobile-bar-loc">{loc.pathname + loc.search}</div>
  }

  try {
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/roadmap']}>
          <RoadmapPage />
          <RouteProbe />
        </MemoryRouter>,
      )
    })

    const bar = host.querySelector<HTMLElement>('[data-mobile-node-bar="true"]')
    expect(bar).toBeTruthy()
    expect(bar!.textContent).toContain('Tool Calling / Schema 校验')
    expect(bar!.textContent).toContain('查看详情')
    expect(bar!.textContent).toContain('去做诊断')

    const viewDetailsBtn = [...bar!.querySelectorAll('button')].find(b => b.textContent?.includes('查看详情'))!
    expect(viewDetailsBtn).toBeTruthy()
    await act(async () => { viewDetailsBtn.click() })
    expect(scrollSpy).toHaveBeenCalledTimes(1)

    await click('上下文预算与压缩')
    expect(bar!.textContent).toContain('上下文预算与压缩')
    expect(bar!.textContent).toContain('继续学习')

    const primaryBtn = [...bar!.querySelectorAll('button')].find(b => b.textContent?.includes('继续学习'))!
    expect(primaryBtn).toBeTruthy()
    await act(async () => { primaryBtn.click() })
    expect(decodeURIComponent(host.querySelector('[data-testid="mobile-bar-loc"]')?.textContent ?? ''))
      .toContain('请带我学习「上下文预算与压缩」')
  } finally {
    HTMLElement.prototype.scrollIntoView = origScrollIntoView
    ai.stages = origStages
  }
})
