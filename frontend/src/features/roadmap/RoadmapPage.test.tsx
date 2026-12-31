import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { RoadmapPage, findRoadmapNode } from './RoadmapPage'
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
    { id: 6, title: '焊点可靠性寿命预测模型', direction_key: 'solder_reliability' },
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
const solder: LearningRoadmap = {
  ...ai,
  goal: { id: 6, title: '焊点可靠性寿命预测模型' },
  direction: { key: 'solder_reliability', title: '焊点可靠性寿命预测（试点）', kind: 'curated_pilot',
    is_preview: true, reason: '只读候选，无自动任务' },
  stages: [{ key: 'solder-foundations', title: '物理基础与失效模式', objective: '分清机制',
    exit_criteria: '指出主导机制', status: 'needs_diagnosis', nodes: [
      { ...aiNode, key: 'solder-scenario', title: '载荷场景与主导损伤机制',
        material_chapter: {
          material_id: 22, material_title: '电子元件焊点可靠性寿命预测模型研究进展（集成技术 2026）',
          chapter_id: 54, chapter_title: '第1讲 导读与引言：焊点为什么难做寿命预测',
        } },
    ] }],
  summary: { ...ai.summary, required_total: 1, current_stage_key: 'solder-foundations',
    next_node_key: 'solder-scenario' },
}

vi.mock('@tanstack/react-query', async importOriginal => {
  const actual = await importOriginal<typeof import('@tanstack/react-query')>()
  return {
    ...actual,
    useQuery: ({ queryKey }: { queryKey: unknown[] }) => {
      const key = queryKey[2]
      return {
        data: key === 'goal:4' ? en :
          key === 'goal:3' ? proven : key === 'goal:5'
            ? { ...ai, goal: null, goal_options: [] } :
            key === 'goal:6' ? solder : ai,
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
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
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
const routeLabels: Record<string, string> = {
  'goal:4': '英语听说',
  'goal:6': '焊点可靠性寿命预测模型',
}
async function openRouteSelect() {
  const trigger = host.querySelector<HTMLButtonElement>('button[aria-label="切换目标或方向"]')!
  if (!Element.prototype.hasPointerCapture) {
    Element.prototype.hasPointerCapture = () => false
  }
  if (!Element.prototype.scrollIntoView) {
    Element.prototype.scrollIntoView = () => {}
  }
  await act(async () => { trigger.click() })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  return [...document.body.querySelectorAll<HTMLElement>('[role="option"]')]
}
async function select(value: string) {
  const options = await openRouteSelect()
  const label = routeLabels[value] ?? value
  const option = options.find(item => item.textContent?.includes(label))
  expect(option, `Missing option: ${value}`).toBeTruthy()
  await act(async () => { option!.click() })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
}

it('shows the same route shell with an honest unknown state and visible next node', async () => {
  await render()
  expect(host.textContent).toContain('AI 应用开发 / Agent / RAG')
  const options = (await openRouteSelect()).map(item => item.textContent ?? '')
  expect(options.join('\n')).not.toContain('查看 AI 应用开发试点')
  expect(options.join('\n')).not.toContain('查看英语学习试点')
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
  await select('goal:4')
  expect(host.textContent).toContain('英语听说')
  expect(host.textContent).toContain('基础句型与语法')
  expect(host.textContent).not.toContain('Tool Calling / Schema 校验')
})

it('links a solder pilot node to its resolved material chapter', async () => {
  await render()
  await select('goal:6')
  expect(host.textContent).toContain('焊点可靠性寿命预测模型')
  const link = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('去学这一讲'))
  expect(link).toBeTruthy()
  expect(link?.getAttribute('title')).toBe('第1讲 导读与引言：焊点为什么难做寿命预测')
  expect(host.textContent).toContain('六阶段试点学习')
  expect(host.textContent).toContain('已掌握 0/1')
  expect([...host.querySelectorAll('button')].some(b => b.textContent?.includes('进入试点学习'))).toBe(true)
})

it('ignores obsolete pilot-direction links instead of rendering sample roadmaps', async () => {
  await render('/roadmap?view=english')
  expect(host.textContent).toContain('AI 应用开发 / Agent / RAG')
  await openRouteSelect()
  expect(document.body.textContent).not.toContain('查看英语学习试点')
  expect(document.body.textContent).not.toContain('查看 AI 应用开发试点')
})

it('shows a real empty state without a goal instead of sample nodes', async () => {
  await render('/roadmap?view=goal:5')
  expect(host.textContent).toContain('还没有学习路线')
  expect(host.textContent).toContain('创建学习目标')
  expect(host.textContent).not.toContain('Tool Calling / Schema')
})

it('renders a different evidence state for another learner and keeps review due separate', async () => {
  await render('/roadmap?view=goal:3')
  expect(host.textContent).toContain('已掌握')
  expect(host.textContent).toContain('复习到期')
  expect(host.textContent).toContain('记录为独立无提示')
  expect(host.textContent).toContain('本路线全部知识节点已掌握（自测通过）')
  expect(host.textContent).not.toContain('查看下一节点')
  expect(host.textContent).not.toContain('已掌握 100%')
})

it('node details give criteria, dimensions and source without writing a task', async () => {
  await render()
  await click('Tool Calling / Schema 校验')
  expect(host.textContent).toContain('五维能力证据')
  expect(host.textContent).toContain('需求与设计')
  expect(host.textContent).toContain('完成条件')
  expect(host.textContent).toContain('AI Coding 生成项目不算独立实现')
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
