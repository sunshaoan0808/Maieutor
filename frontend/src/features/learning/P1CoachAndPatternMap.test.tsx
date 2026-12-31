import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import type { FolderMindmapResponse } from '../../services/materialApi'
import type {
  ExamPatternGroup,
  ExamPatternMapResponse,
  P1ProactiveSuggestion,
  P1ReportSignals,
  P1RetestStatus,
  P1ScaffoldHint,
  QuestionSourcesResponse,
} from '../../services/questionDistillationApi'
import type { TodayPrimaryActionResponse } from '../../services/todayApi'
import { ExamPatternMapPanel } from '../materials/ExamPatternMapPanel'
import { FolderMindmapView } from '../materials/FolderMindmapView'
import { QuestionDistillationPill } from '../materials/QuestionDistillationPill'
import { QuestionScaffoldHint } from './QuestionScaffoldHint'
import { RetestIntervalBadge } from './RetestIntervalBadge'
import { PracticeFeedback, type CoachPracticeFeedback } from '../coach/PracticeFeedback'
import { QuestionSetCard, readQuestionSets } from '../coach/QuestionSetCard'
import { P1BehaviorSuggestionCard } from '../today/P1BehaviorSuggestionCard'
import { TodayPrimaryActionCard } from '../today/TodayPrimaryActionCard'
import { LearningGrowthSignals } from '../report/LearningGrowthSignals'

const qdMocks = vi.hoisted(() => ({
  getExamPatternMap: vi.fn(),
  getP1BehaviorSummary: vi.fn(),
  submitP1BehaviorFeedback: vi.fn(),
  planTargetedPractice: vi.fn(),
  listQuestionSources: vi.fn(),
  runTier1QuestionScan: vi.fn(),
  syncQuestionSources: vi.fn(),
}))

const matMocks = vi.hoisted(() => ({
  getFolderMindmap: vi.fn(),
  updateFolderMindmap: vi.fn(),
  reorganizeFolderMindmap: vi.fn(),
  exportFolderMindmapToNote: vi.fn(),
  updateMaterialDocRole: vi.fn(),
  getFolderDistillation: vi.fn(),
  triggerFolderDistillation: vi.fn(),
  exportFolderDistillationSkill: vi.fn(),
}))

vi.mock('../../services/questionDistillationApi', async original => {
  const actual = await original<typeof import('../../services/questionDistillationApi')>()
  return {
    ...actual,
    getExamPatternMap: (...args: unknown[]) => qdMocks.getExamPatternMap(...args),
    getP1BehaviorSummary: (...args: unknown[]) => qdMocks.getP1BehaviorSummary(...args),
    submitP1BehaviorFeedback: (...args: unknown[]) => qdMocks.submitP1BehaviorFeedback(...args),
    planTargetedPractice: (...args: unknown[]) => qdMocks.planTargetedPractice(...args),
    listQuestionSources: (...args: unknown[]) => qdMocks.listQuestionSources(...args),
    runTier1QuestionScan: (...args: unknown[]) => qdMocks.runTier1QuestionScan(...args),
    syncQuestionSources: (...args: unknown[]) => qdMocks.syncQuestionSources(...args),
  }
})

vi.mock('../../services/materialApi', async original => {
  const actual = await original<typeof import('../../services/materialApi')>()
  return {
    ...actual,
    getFolderMindmap: (...args: unknown[]) => matMocks.getFolderMindmap(...args),
    updateFolderMindmap: (...args: unknown[]) => matMocks.updateFolderMindmap(...args),
    reorganizeFolderMindmap: (...args: unknown[]) => matMocks.reorganizeFolderMindmap(...args),
    exportFolderMindmapToNote: (...args: unknown[]) => matMocks.exportFolderMindmapToNote(...args),
    updateMaterialDocRole: (...args: unknown[]) => matMocks.updateMaterialDocRole(...args),
    getFolderDistillation: (...args: unknown[]) => matMocks.getFolderDistillation(...args),
    triggerFolderDistillation: (...args: unknown[]) => matMocks.triggerFolderDistillation(...args),
    exportFolderDistillationSkill: (...args: unknown[]) => matMocks.exportFolderDistillationSkill(...args),
  }
})

const FORBIDDEN_UI_JARGON = [
  'Tier 0',
  'Tier 1',
  'Tier 2',
  'structural_signature',
  'novel_vs_sibling',
  'item_revision',
  'L1',
  'L2',
  'L3',
  'L4',
  'L5',
  '五级支架',
  '支架渐撤',
  '独立掌握 L2',
  'teaching_move',
  'usability_level',
  'verifiable',
  'reserved',
  'UTC 48h 阈值',
  'A/A 对照',
  'IRT',
  '马虎',
  '粗心',
  '记性差',
] as const

function makePattern(index: number, overrides: Partial<ExamPatternGroup> = {}): ExamPatternGroup {
  return {
    pattern_key: `pat_${index}`,
    capability_tag: `高频考法 ${index}`,
    typical_condition_flip: `常把连续区间改为开区间并改变端点条件 ${index}`,
    appeared_years: 3,
    comparable_years: 4,
    year_coverage_label: '3/4 年出现',
    years: [2022, 2023, 2024],
    exam_count: 3,
    textbook_count: 2,
    wrong_count: index === 1 ? 1 : 0,
    personal_status: index === 1 ? 'needs_attention' : index === 2 ? 'steady' : 'unpracticed',
    representative_sources: [
      {
        question_source_id: 100 + index,
        material_id: 2024,
        material_title: '2024 高数真题卷',
        year: 2024,
        item_no: `第${index + 1}题`,
        locator: `p.${index + 2}`,
        page_no: index + 2,
        stem_preview: `设函数在区间上满足条件 ${index}`,
      },
    ],
    ...overrides,
  }
}

function makePatternMap(patternCount = 7): ExamPatternMapResponse {
  return {
    scope_label: '高等数学真题',
    comparable_years: [2021, 2022, 2023, 2024],
    excluded_years: [
      {
        year: 2020,
        material_id: 2020,
        title: '2020 高数真题扫描件',
        reason: '题干文本尚未提取完整',
      },
    ],
    total_exam_materials: 5,
    comparable_exam_materials: 4,
    patterns: Array.from({ length: patternCount }, (_, idx) => makePattern(idx + 1)),
    interleaving_available: true,
  }
}

function sampleMindmap(): FolderMindmapResponse {
  return {
    folder_path: '考研数学/真题',
    folder_name: '真题',
    mindmap_source: 'mindmap\n  root((真题))\n    极限与连续\n      等价无穷小\n',
    source_kind: 'merged',
    reorganized_by_ai: false,
    is_custom_edited: false,
    included_count: 1,
    skipped_exam_count: 4,
    skipped_other_count: 0,
    files: [
      {
        id: 1,
        title: '高数讲义',
        display_name: '高数讲义',
        file_type: 'pdf',
        doc_role: 'textbook',
        doc_role_source: 'auto',
        has_detailed_mindmap: true,
        included: true,
        chapter_count: 4,
        sub_folder: '',
      },
    ],
  }
}

let host: HTMLDivElement
let root: Root
let client: QueryClient

function flush() {
  return new Promise(resolve => setTimeout(resolve, 20))
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  if (typeof globalThis.ResizeObserver === 'undefined') {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    )
  }
  vi.clearAllMocks()
  qdMocks.submitP1BehaviorFeedback.mockResolvedValue({ ok: true })
  qdMocks.planTargetedPractice.mockResolvedValue({
    mode: 'practice',
    requested_count: 1,
    count: 1,
    items: [],
  })
  matMocks.getFolderDistillation.mockResolvedValue(null)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  })
})

afterEach(async () => {
  await act(async () => {
    root.unmount()
  })
  vi.unstubAllGlobals()
  client.clear()
  host.remove()
})

describe('P1-01 ExamPatternMapPanel, FolderMindmapView & QuestionDistillationPill', () => {
  it('shows Top 5 cards by default, honest excluded-years disclosure, 3 separate counts, and source jump', async () => {
    const onOpenMaterial = vi.fn()
    const onPracticePattern = vi.fn()
    const data = makePatternMap(7)

    await act(async () => {
      root.render(
        <ExamPatternMapPanel
          data={data}
          onOpenMaterial={onOpenMaterial}
          onPracticePattern={onPracticePattern}
        />,
      )
    })

    // Honest 1-line coverage header
    expect(host.textContent).toContain('已汇总 4 份真题')
    expect(host.textContent).toContain('1 份待补全')
    expect(host.textContent).not.toContain('2020 高数真题扫描件')

    // Click excluded years disclosure
    const excludedBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('1 份待补全'),
    )!
    await act(async () => {
      excludedBtn.click()
    })
    expect(host.textContent).toContain('2020 高数真题扫描件')
    expect(host.textContent).toContain('题干文本尚未提取完整')

    // Default Top 5 cards only; remaining 2 collapsed
    expect(host.querySelectorAll('[data-pattern-card]')).toHaveLength(5)
    expect(host.textContent).toContain('高频考法 5')
    expect(host.textContent).not.toContain('高频考法 6')
    expect(host.textContent).toContain('展开其余 2 类考法')

    // Collapsed card hides detailed counts and secondary buttons
    expect(host.textContent).not.toContain('真题 3')
    expect(host.textContent).not.toContain('只练原题')
    expect(host.textContent).not.toContain('混排易混题')

    // Click first card to expand 3 separate counts, source jump, and secondary actions
    const firstCardSummary = host.querySelector<HTMLButtonElement>(
      '[data-pattern-card="pat_1"] button[aria-expanded]',
    )!
    await act(async () => {
      firstCardSummary.click()
    })

    expect(host.textContent).toContain('真题 3')
    expect(host.textContent).toContain('教材 2')
    expect(host.textContent).toContain('错题 1')
    expect(host.textContent).toContain('2024 第2题 · 查看原题')
    expect(host.textContent).toContain('只练原题')
    expect(host.textContent).toContain('混排易混题')

    // Source jump calls onOpenMaterial
    const jumpBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('2024 第2题 · 查看原题'),
    )!
    await act(async () => {
      jumpBtn.click()
    })
    expect(onOpenMaterial).toHaveBeenCalledWith(2024)

    // Secondary actions fire with correct flags
    const originalsBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('只练原题'),
    )!
    const interleaveBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('混排易混题'),
    )!
    await act(async () => {
      originalsBtn.click()
      interleaveBtn.click()
    })
    expect(onPracticePattern).toHaveBeenCalledWith(data.patterns[0], { originalsOnly: true })
    expect(onPracticePattern).toHaveBeenCalledWith(data.patterns[0], { interleave: true })

    // Expanding remaining patterns shows all 7 cards
    const expandAllBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('展开其余 2 类考法'),
    )!
    await act(async () => {
      expandAllBtn.click()
    })
    expect(host.querySelectorAll('[data-pattern-card]')).toHaveLength(7)
    expect(host.textContent).toContain('高频考法 7')
  })

  it('shows 导图 | 考法 segmented tab in FolderMindmapView only for exam folders and hides it for normal folders', async () => {
    matMocks.getFolderMindmap.mockResolvedValue(sampleMindmap())
    qdMocks.getExamPatternMap.mockResolvedValue(makePatternMap(3))

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={client}>
            <TooltipProvider>
              <FolderMindmapView folderPath="考研数学/真题" onBack={vi.fn()} />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await act(async () => {
      await flush()
    })

    const patternTab = Array.from(host.querySelectorAll<HTMLButtonElement>('button[role="radio"]')).find(
      btn => btn.textContent?.trim() === '考法',
    )
    expect(patternTab).toBeDefined()

    await act(async () => {
      patternTab!.click()
    })
    expect(host.querySelector('[data-exam-pattern-map="true"]')).not.toBeNull()
    expect(host.textContent).toContain('高频考法 1')

    // Re-render for a normal non-exam folder: segmented tab must disappear completely
    qdMocks.getExamPatternMap.mockResolvedValue({
      scope_label: '普通笔记',
      comparable_years: [],
      excluded_years: [],
      total_exam_materials: 0,
      comparable_exam_materials: 0,
      patterns: [],
      interleaving_available: false,
    })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={client}>
            <TooltipProvider>
              <FolderMindmapView folderPath="日常笔记" onBack={vi.fn()} />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await act(async () => {
      await flush()
    })

    const hiddenTab = Array.from(host.querySelectorAll<HTMLButtonElement>('button[role="radio"]')).find(
      btn => btn.textContent?.trim() === '考法' || btn.textContent?.trim() === '题型',
    )
    expect(hiddenTab).toBeUndefined()
  })

  it('renders universal practice labels with zero 真题/暂无可比年份 copy for undated elementary/textbook folders', async () => {
    const undatedMap: ExamPatternMapResponse = {
      scope_label: '小学三年级数学',
      comparable_years: [],
      excluded_years: [
        {
          year: null,
          material_id: 901,
          title: '小学数学2000题扫描件.pdf',
          reason: '题干文本尚未提取完整',
        },
      ],
      total_exam_materials: 1,
      comparable_exam_materials: 1,
      total_practice_materials: 3,
      has_year_dimension: false,
      collection_mode: 'practice_collection',
      patterns: [
        makePattern(1, {
          capability_tag: '植树问题',
          appeared_years: 0,
          comparable_years: 0,
          year_coverage_label: '',
          years: [],
          exam_count: 3,
          textbook_count: 2,
          wrong_count: 1,
          representative_sources: [
            {
              question_source_id: 501,
              material_id: 301,
              material_title: '小学数学2000题.pdf',
              year: null,
              item_no: '第1题',
              locator: 'p.1',
              page_no: 1,
              stem_preview: '小路长 100 米，每隔 5 米栽一棵树',
            },
          ],
        }),
        makePattern(2, {
          capability_tag: '两位数乘法',
          appeared_years: 0,
          comparable_years: 0,
          year_coverage_label: '暂无可比年份',
          years: [],
          exam_count: 0,
          textbook_count: 4,
          wrong_count: 0,
          representative_sources: [
            {
              question_source_id: 502,
              material_id: 302,
              material_title: '三年级上册第3单元课后习题.pdf',
              year: null,
              item_no: '第2题',
              locator: 'p.3',
              page_no: 3,
              stem_preview: '列竖式计算 24 × 13',
            },
          ],
        }),
        makePattern(3, { capability_tag: '周长计算', year_coverage_label: '', years: [], comparable_years: 0, appeared_years: 0 }),
        makePattern(4, { capability_tag: '分数初步', year_coverage_label: '', years: [], comparable_years: 0, appeared_years: 0 }),
        makePattern(5, { capability_tag: '时分秒换算', year_coverage_label: '', years: [], comparable_years: 0, appeared_years: 0 }),
        makePattern(6, { capability_tag: '归一问题', year_coverage_label: '', years: [], comparable_years: 0, appeared_years: 0 }),
      ],
      interleaving_available: true,
    }

    await act(async () => {
      root.render(
        <ExamPatternMapPanel
          data={undatedMap}
          onOpenMaterial={vi.fn()}
          onPracticePattern={vi.fn()}
        />,
      )
    })

    // Header uses practice wording, never 真题 or 暂无可比年份
    expect(host.textContent).toContain('已汇总 3 份练习')
    expect(host.textContent).toContain('展开其余 1 类题型')
    expect(host.textContent).not.toContain('真题')
    expect(host.textContent).not.toContain('暂无可比年份')

    // Excluded disclosure uses generic 待补全资料 aria-label
    const excludedBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('1 份待补全'),
    )!
    await act(async () => {
      excludedBtn.click()
    })
    const excludedPanel = host.querySelector('[data-excluded-years="open"]')
    expect(excludedPanel?.getAttribute('aria-label')).toBe('待补全资料')

    // Expand mixed workbook+textbook pattern -> shows 练习题 3, 教材 2, 错题 1 (zero 真题)
    const firstSummary = host.querySelector<HTMLButtonElement>('[data-pattern-card="pat_1"] button[aria-expanded]')!
    await act(async () => {
      firstSummary.click()
    })
    expect(host.textContent).toContain('练习题 3')
    expect(host.textContent).toContain('教材 2')
    expect(host.textContent).toContain('错题 1')
    expect(host.textContent).not.toContain('真题')
    expect(host.textContent).not.toContain('暂无可比年份')

    // Expand textbook-only pattern (exam_count=0, textbook_count=4) -> omits 练习题 0, shows 教材 4
    const secondSummary = host.querySelector<HTMLButtonElement>('[data-pattern-card="pat_2"] button[aria-expanded]')!
    await act(async () => {
      secondSummary.click()
    })
    expect(host.textContent).not.toContain('练习题 0')
    expect(host.textContent).toContain('教材 4')
    expect(host.textContent).not.toContain('真题')
    expect(host.textContent).not.toContain('暂无可比年份')

    // FolderMindmapView renders 导图 | 题型 (not 考法) for undated practice/textbook folders
    matMocks.getFolderMindmap.mockResolvedValue({
      ...sampleMindmap(),
      folder_path: '小学三年级数学',
      folder_name: '小学三年级数学',
    })
    qdMocks.getExamPatternMap.mockResolvedValue(undatedMap)

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={client}>
            <TooltipProvider>
              <FolderMindmapView folderPath="小学三年级数学" onBack={vi.fn()} />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await act(async () => {
      await flush()
    })

    const radioLabels = Array.from(host.querySelectorAll<HTMLButtonElement>('button[role="radio"]')).map(
      btn => btn.textContent?.trim(),
    )
    expect(radioLabels).toEqual(['导图', '题型'])
  })

  it('keeps dated multi-year exam copy (已汇总 N 份真题, 6/8 年, 真题) intact when has_year_dimension is true', async () => {
    const datedMap: ExamPatternMapResponse = {
      ...makePatternMap(2),
      comparable_years: [2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024],
      total_exam_materials: 8,
      comparable_exam_materials: 8,
      total_practice_materials: 8,
      has_year_dimension: true,
      collection_mode: 'dated_exams',
      patterns: [
        makePattern(1, {
          appeared_years: 6,
          comparable_years: 8,
          year_coverage_label: '6/8 年',
          exam_count: 6,
          textbook_count: 1,
          wrong_count: 2,
        }),
      ],
    }

    await act(async () => {
      root.render(
        <ExamPatternMapPanel
          data={datedMap}
          onOpenMaterial={vi.fn()}
          onPracticePattern={vi.fn()}
        />,
      )
    })

    expect(host.textContent).toContain('已汇总 8 份真题')
    expect(host.textContent).toContain('6/8 年')
    const firstSummary = host.querySelector<HTMLButtonElement>('[data-pattern-card="pat_1"] button[aria-expanded]')!
    await act(async () => {
      firstSummary.click()
    })
    expect(host.textContent).toContain('真题 6')
  })

  it('shows a tiny collapsed 高频考法 list inside QuestionDistillationPill popover when patterns exist', async () => {
    const prefetched: QuestionSourcesResponse = {
      material_id: 18,
      chapter_id: null,
      progress: {
        total_indexed: 5,
        tier1_scanned: 5,
        tier2_deep: 0,
        needs_check: 0,
        disputed: 0,
        pending_scan: 0,
      },
      sources: [],
    }
    const patterns = [makePattern(1), makePattern(2), makePattern(3), makePattern(4)]

    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <QuestionDistillationPill materialId={18} prefetched={prefetched} patterns={patterns} />
        </QueryClientProvider>,
      )
    })

    const trigger = host.querySelector<HTMLButtonElement>('button')!
    await act(async () => {
      trigger.click()
    })

    const popToggle = Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn =>
      btn.textContent?.includes('高频考法'),
    )
    expect(popToggle).toBeDefined()
    expect(document.body.textContent).not.toContain('高频考法 1')

    await act(async () => {
      popToggle!.click()
    })

    expect(document.body.textContent).toContain('高频考法 1')
    expect(document.body.textContent).toContain('高频考法 3')
    // Capped at 3 items inside compact popover
    expect(document.body.textContent).not.toContain('高频考法 4')
  })
})

describe('P1-03 QuestionScaffoldHint & QuestionSetCard embedding', () => {
  it('supports line, chip, and on_demand_only click-to-reveal + opt-out cleanly', async () => {
    const onOptOut = vi.fn()
    const onRequestHint = vi.fn()

    // 1. line mode
    const lineHint: P1ScaffoldHint = {
      skill_key: 'limit_continuity',
      ui_hint_mode: 'line',
      hint_text: '先检查分段点左右极限是否相等',
      on_demand_hints: [],
      routine_reminders_paused: false,
    }
    await act(async () => {
      root.render(<QuestionScaffoldHint scaffoldHint={lineHint} onOptOut={onOptOut} />)
    })
    expect(host.textContent).toContain('先检查分段点左右极限是否相等')
    expect(host.textContent).toContain('自己来')

    const optOutBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.trim() === '自己来',
    )!
    await act(async () => {
      optOutBtn.click()
    })
    expect(onOptOut).toHaveBeenCalledWith('limit_continuity')
    expect(host.textContent).toBe('')

    // 2. chip mode
    const chipHint: P1ScaffoldHint = {
      skill_key: 'chain_rule',
      ui_hint_mode: 'chip',
      hint_text: '先核对条件',
      on_demand_hints: [],
      routine_reminders_paused: false,
    }
    await act(async () => {
      root.render(<QuestionScaffoldHint key="chip" scaffoldHint={chipHint} />)
    })
    expect(host.textContent).toBe('先核对条件')

    // 3. on_demand_only mode: 0 default lines, reveals 1 hint per click
    const onDemandHint: P1ScaffoldHint = {
      skill_key: 'integral_substitution',
      ui_hint_mode: 'on_demand_only',
      hint_text: '不会直接显示',
      on_demand_hints: ['第一步：观察根号内表达式', '第二步：尝试三角代换'],
      routine_reminders_paused: false,
    }
    await act(async () => {
      root.render(
        <QuestionScaffoldHint
          key="od"
          scaffoldHint={onDemandHint}
          onRequestHint={onRequestHint}
        />,
      )
    })
    expect(host.textContent).toContain('需要提示')
    expect(host.textContent).not.toContain('不会直接显示')
    expect(host.textContent).not.toContain('第一步：观察根号内表达式')

    const needBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('需要提示'),
    )!
    await act(async () => {
      needBtn.click()
    })
    expect(onRequestHint).toHaveBeenCalledWith('integral_substitution', 0)
    expect(host.textContent).toContain('第一步：观察根号内表达式')
    expect(host.textContent).not.toContain('第二步：尝试三角代换')

    const moreBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('再看一条提示'),
    )!
    await act(async () => {
      moreBtn.click()
    })
    expect(onRequestHint).toHaveBeenCalledWith('integral_substitution', 1)
    expect(host.textContent).toContain('第二步：尝试三角代换')

    // 4. paused with no on-demand hints -> renders null
    await act(async () => {
      root.render(
        <QuestionScaffoldHint
          key="paused"
          scaffoldHint={{
            skill_key: 'paused_skill',
            ui_hint_mode: 'line',
            hint_text: '已暂停的提示',
            on_demand_hints: [],
            routine_reminders_paused: true,
          }}
        />,
      )
    })
    expect(host.innerHTML).toBe('')
  })

  it('embeds QuestionScaffoldHint inside QuestionSetCard cleanly', async () => {
    const [block] = readQuestionSets([
      {
        version: 2,
        action: 'submit_inline',
        kind: 'question_set',
        title: '边界条件小练',
        block_id: '22222222-3333-4444-8555-666666666666',
        questions: [
          {
            id: 1,
            text: '判断函数在闭区间上是否满足罗尔定理',
            format: 'free_text',
            scaffold_hint: {
              skill_key: 'rolle_theorem',
              ui_hint_mode: 'chip',
              hint_text: '先核对条件',
              on_demand_hints: [],
              routine_reminders_paused: false,
            },
          },
        ],
        source_refs: [],
      },
    ])

    await act(async () => {
      root.render(
        <QuestionSetCard
          block={block}
          userId={1}
          conversationId={2}
          messageId={3}
          onAppend={() => true}
        />,
      )
    })

    expect(host.querySelector('[data-scaffold-hint="chip"]')).not.toBeNull()
    expect(host.textContent).toContain('先核对条件')
  })
})

describe('P1-02 PracticeFeedback Refutation CTA & P1BehaviorSuggestionCard Evidence Disclosure', () => {
  it('renders 1 quiet refutation CTA in PracticeFeedback only on non-correct results with offer', async () => {
    const onStartCounterfactual = vi.fn()
    const wrongRecord: CoachPracticeFeedback = {
      recorded: true,
      event_id: 11,
      verdict: 'wrong',
      concept_name: '中值定理',
      counterfactual_offer: {
        eligible: true,
        chapter_id: 3,
        target_goal: '中值定理边界条件',
      },
    }
    const correctRecord: CoachPracticeFeedback = {
      recorded: true,
      event_id: 12,
      verdict: 'correct',
      concept_name: '导数定义',
      counterfactual_offer: { eligible: true },
    }

    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <PracticeFeedback
            records={[wrongRecord, correctRecord]}
            onStartCounterfactual={onStartCounterfactual}
          />
        </QueryClientProvider>,
      )
    })

    const ctaButtons = Array.from(host.querySelectorAll('button')).filter(btn =>
      btn.textContent?.includes('做 1 道只改 1 个条件的对比题'),
    )
    expect(ctaButtons).toHaveLength(1)

    await act(async () => {
      ctaButtons[0].click()
    })
    expect(onStartCounterfactual).toHaveBeenCalledWith(wrongRecord, wrongRecord.counterfactual_offer)
  })

  it('reveals verbatim evidence quotes on click and sends exclude_evidence feedback', async () => {
    const suggestion: P1ProactiveSuggestion = {
      eligible: true,
      skill_key: 'boundary_check',
      headline: '最近两道题都在端点条件处卡住，做 1 道对比题确认一下边界。',
      action_label: '试 1 题',
      evidence_count: 2,
      evidence_quotes: [
        { root_id: 'ev_1', quote: '直接套用公式，漏看了闭区间端点条件', occurred_at: '2026-12-20T10:00:00Z' },
        { root_id: 'ev_2', quote: '忽略了分段点处导数不存在的前提', occurred_at: '2026-12-22T14:00:00Z' },
      ],
    }

    await act(async () => {
      root.render(<P1BehaviorSuggestionCard suggestion={suggestion} />)
    })

    expect(host.textContent).toContain(suggestion.headline)
    expect(host.textContent).toContain('试 1 题')
    expect(host.textContent).toContain('稍后')
    expect(host.textContent).toContain('不准确')
    // Evidence is collapsed by default
    expect(host.textContent).not.toContain('直接套用公式，漏看了闭区间端点条件')

    const basisBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('依据'),
    )!
    await act(async () => {
      basisBtn.click()
    })
    expect(host.textContent).toContain('直接套用公式，漏看了闭区间端点条件')

    const excludeBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.trim() === '排除',
    )!
    await act(async () => {
      excludeBtn.click()
    })
    expect(qdMocks.submitP1BehaviorFeedback).toHaveBeenCalledWith({
      action: 'exclude_evidence',
      skill_key: 'boundary_check',
      evidence_root_id: 'ev_1',
    })
    expect(host.textContent).not.toContain('直接套用公式，漏看了闭区间端点条件')
    expect(host.textContent).toContain('忽略了分段点处导数不存在的前提')
  })

  it('renders nothing in P1BehaviorSuggestionCard when eligible is false', async () => {
    await act(async () => {
      root.render(
        <P1BehaviorSuggestionCard
          suggestion={{
            eligible: false,
            skill_key: 'none',
            headline: '不应展示',
            action_label: '试 1 题',
            evidence_count: 0,
            evidence_quotes: [],
          }}
        />,
      )
    })
    expect(host.innerHTML).toBe('')
  })
})

describe('P1-04 RetestIntervalBadge, TodayPrimaryActionCard & LearningGrowthSignals', () => {
  it('renders 独立复测 only when meets_48h_no_help is true, never faking 48h on too_early or unknown', async () => {
    const ready: P1RetestStatus = {
      status: 'ready_48h',
      meets_48h_no_help: true,
      elapsed_utc_hours: 52,
      badge_label: '独立复测',
      then_summary: '上次需要提示端点连续性',
      now_summary: '这次独立完成了边界检查',
    }
    const tooEarly: P1RetestStatus = {
      status: 'too_early',
      meets_48h_no_help: false,
      elapsed_utc_hours: 12,
      badge_label: '距上次提示 12 小时',
      then_summary: null,
      now_summary: null,
    }
    const fakeReadyWithoutFlag: P1RetestStatus = {
      status: 'ready_48h',
      meets_48h_no_help: false,
      elapsed_utc_hours: 50,
      badge_label: '独立复测',
      then_summary: null,
      now_summary: null,
    }

    await act(async () => {
      root.render(
        <div>
          <div data-case="ready"><RetestIntervalBadge status={ready} /></div>
          <div data-case="early"><RetestIntervalBadge status={tooEarly} /></div>
          <div data-case="unverified"><RetestIntervalBadge status={fakeReadyWithoutFlag} /></div>
        </div>,
      )
    })

    const readyEl = host.querySelector('[data-case="ready"]')!
    expect(readyEl.querySelector('[data-tone="ready"]')).not.toBeNull()
    expect(readyEl.textContent).toContain('独立复测')
    expect(readyEl.textContent).toContain('上次')
    expect(readyEl.textContent).toContain('上次需要提示端点连续性')
    expect(readyEl.textContent).toContain('这次')
    expect(readyEl.textContent).toContain('这次独立完成了边界检查')

    const earlyEl = host.querySelector('[data-case="early"]')!
    expect(earlyEl.querySelector('[data-tone="early"]')).not.toBeNull()
    expect(earlyEl.textContent).toContain('距上次提示 12 小时')
    expect(earlyEl.textContent).not.toContain('独立复测')

    const unverifiedEl = host.querySelector('[data-case="unverified"]')!
    expect(unverifiedEl.querySelector('[data-tone="unknown"]')).not.toBeNull()
    expect(unverifiedEl.textContent).toContain('间隔待确认')
    expect(unverifiedEl.textContent).not.toContain('独立复测')
  })

  it('wires RetestIntervalBadge gently into TodayPrimaryActionCard with zero noise when absent', async () => {
    const baseData: TodayPrimaryActionResponse = {
      primary_action: {
        kind: 'due_retest',
        badge: '今日复测',
        title: '复测洛必达法则适用条件',
        handoff: '隔了一段时间，先独立试一题确认是否稳了。',
        cta: '开始复测',
        route: '/review',
        estimated_minutes: 5,
      },
      counts: { due_retests: 2, due_reviews: 0, due_anki: 0, total_due: 2 },
    }

    await act(async () => {
      root.render(
        <MemoryRouter>
          <TodayPrimaryActionCard data={baseData} loading={false} />
        </MemoryRouter>,
      )
    })
    expect(host.querySelector('[data-retest-interval-badge]')).toBeNull()

    await act(async () => {
      root.render(
        <MemoryRouter>
          <TodayPrimaryActionCard
            data={baseData}
            loading={false}
            retestStatus={{
              status: 'ready_48h',
              meets_48h_no_help: true,
              elapsed_utc_hours: 60,
              badge_label: '独立复测',
              then_summary: null,
              now_summary: null,
            }}
          />
        </MemoryRouter>,
      )
    })
    expect(host.querySelector('[data-retest-interval-badge][data-tone="ready"]')).not.toBeNull()
    expect(host.textContent).toContain('独立复测')
  })

  it('renders nothing in LearningGrowthSignals when has_comparable_data is false, and at most 3 calm numeric tiles when true', async () => {
    const emptySignals: P1ReportSignals = {
      independent_completed: 0,
      independent_opportunities: 0,
      retest_48h_passed: 0,
      retest_48h_total: 0,
      novel_transfer_passed: 0,
      has_comparable_data: false,
    }
    await act(async () => {
      root.render(<LearningGrowthSignals signals={emptySignals} />)
    })
    expect(host.innerHTML).toBe('')

    const realSignals: P1ReportSignals = {
      independent_completed: 4,
      independent_opportunities: 5,
      retest_48h_passed: 2,
      retest_48h_total: 3,
      novel_transfer_passed: 1,
      has_comparable_data: true,
    }
    await act(async () => {
      root.render(<LearningGrowthSignals signals={realSignals} />)
    })
    expect(host.querySelectorAll('[data-signal-tile]')).toHaveLength(3)
    expect(host.querySelectorAll('p')).toHaveLength(0)
    expect(host.textContent).toContain('独立完成')
    expect(host.textContent).toContain('4 / 5 题')
    expect(host.textContent).toContain('48 小时后复测通过')
    expect(host.textContent).toContain('2 / 3 项')
    expect(host.textContent).toContain('换场景独立通过')
    expect(host.textContent).toContain('1 项')
  })
})

describe('Strict UI Jargon Blacklist across all P1 components', () => {
  it('never leaks any forbidden internal term in rendered text across all P1 surfaces', async () => {
    const patternMap = makePatternMap(6)
    const suggestion: P1ProactiveSuggestion = {
      eligible: true,
      skill_key: 'boundary_check',
      headline: '最近在端点条件上容易漏一步，做 1 题核对一下。',
      action_label: '试 1 题',
      evidence_count: 1,
      evidence_quotes: [
        { root_id: 'ev_1', quote: '漏看了闭区间连续条件', occurred_at: '2026-12-20T10:00:00Z' },
      ],
    }
    const signals: P1ReportSignals = {
      independent_completed: 3,
      independent_opportunities: 4,
      retest_48h_passed: 2,
      retest_48h_total: 2,
      novel_transfer_passed: 1,
      has_comparable_data: true,
    }

    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <div>
            <ExamPatternMapPanel data={patternMap} onOpenMaterial={vi.fn()} onPracticePattern={vi.fn()} />
            <QuestionScaffoldHint
              scaffoldHint={{
                skill_key: 'k1',
                ui_hint_mode: 'line',
                hint_text: '先看题目给的条件范围',
                on_demand_hints: [],
                routine_reminders_paused: false,
              }}
            />
            <QuestionScaffoldHint
              scaffoldHint={{
                skill_key: 'k2',
                ui_hint_mode: 'chip',
                hint_text: '先核对条件',
                on_demand_hints: [],
                routine_reminders_paused: false,
              }}
            />
            <QuestionScaffoldHint
              scaffoldHint={{
                skill_key: 'k3',
                ui_hint_mode: 'on_demand_only',
                hint_text: '',
                on_demand_hints: ['尝试画图看趋势'],
                routine_reminders_paused: false,
              }}
            />
            <PracticeFeedback
              records={[
                {
                  recorded: true,
                  event_id: 99,
                  verdict: 'wrong',
                  concept_name: '极限判定',
                  counterfactual_offer: { eligible: true },
                },
              ]}
              onStartCounterfactual={vi.fn()}
            />
            <P1BehaviorSuggestionCard suggestion={suggestion} />
            <RetestIntervalBadge
              status={{
                status: 'ready_48h',
                meets_48h_no_help: true,
                elapsed_utc_hours: 54,
                badge_label: '独立复测',
                then_summary: '上次卡在边界条件',
                now_summary: '这次独立写出完整步骤',
              }}
            />
            <RetestIntervalBadge
              status={{
                status: 'too_early',
                meets_48h_no_help: false,
                elapsed_utc_hours: 8,
                badge_label: '距上次提示 8 小时',
                then_summary: null,
                now_summary: null,
              }}
            />
            <RetestIntervalBadge
              status={{
                status: 'unknown',
                meets_48h_no_help: false,
                elapsed_utc_hours: null,
                badge_label: '间隔待确认',
                then_summary: null,
                now_summary: null,
              }}
            />
            <LearningGrowthSignals signals={signals} />
          </div>
        </QueryClientProvider>,
      )
    })

    // Expand all interactive disclosures so hidden text is checked too
    const buttonsToOpen = Array.from(host.querySelectorAll<HTMLButtonElement>('button')).filter(btn => {
      const text = btn.textContent ?? ''
      return (
        text.includes('份待补全')
        || text.includes('高频考法 1')
        || text.includes('需要提示')
        || text.includes('依据')
      )
    })
    for (const btn of buttonsToOpen) {
      await act(async () => {
        btn.click()
      })
    }

    const renderedText = host.textContent ?? ''
    for (const term of FORBIDDEN_UI_JARGON) {
      expect(renderedText, `Forbidden UI jargon leaked: ${term}`).not.toContain(term)
    }
  })
})
