import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { useLocaleStore } from '../../i18n'
import type {
  MemoryCompactionOverview,
  MemoryCompactionProposal,
  MemoryCompactionScanResponse,
} from '../../services/memoryApi'
import type { CoachMetacognitiveInsight } from '../../services/coachApi'
import { MemoryCompactionPanel } from './MemoryCompactionPanel'
import { CoachInsightsPanel } from './CoachInsightsPanel'

const memoryApi = vi.hoisted(() => ({
  applyMemoryCompaction: vi.fn(),
  dismissMemoryCompaction: vi.fn(),
  undoMemoryCompaction: vi.fn(),
  narrowMemoryCompaction: vi.fn(),
}))

const coachApi = vi.hoisted(() => ({
  listCoachInsights: vi.fn(),
  refreshCoachInsights: vi.fn(),
  respondToCoachInsight: vi.fn(),
  deleteCoachInsight: vi.fn(),
  batchDeleteCoachInsights: vi.fn(),
}))

vi.mock('../../services/memoryApi', async importOriginal => ({
  ...await importOriginal<typeof import('../../services/memoryApi')>(),
  ...memoryApi,
}))

vi.mock('../../services/coachApi', async importOriginal => ({
  ...await importOriginal<typeof import('../../services/coachApi')>(),
  ...coachApi,
}))

let root: Root
let host: HTMLDivElement
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  useLocaleStore.getState().setLocale('zh-CN')
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => { root.unmount() })
  client.clear()
  host.remove()
})

const settle = async () => {
  await act(async () => { await new Promise(r => setTimeout(r, 20)) })
}

function findBtn(label: string): HTMLButtonElement {
  const btn = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes(label))
  if (!btn) throw new Error(`Button not found: ${label}`)
  return btn
}

describe('MemoryCompactionPanel', () => {
  const proposal: MemoryCompactionProposal = {
    id: 'cp_1',
    compaction_type: 'evolve',
    status: 'pending',
    title: '整合操作系统内存管理薄弱点',
    reason: '三条零散记录指向同一根因：对多级页表地址拆分不够熟练。',
    source_memory_ids: [101, 102],
    source_memories: [
      { id: 101, memory_key: 'w1', memory_value: '页表映射容易混淆', category: 'weakness', confidence: 0.8 },
      { id: 102, memory_key: 'w2', memory_value: '二级页表偏移计算常出错', category: 'weakness', confidence: 0.85 },
    ],
    proposed_key: 'os_paging_root_gap',
    proposed_value: '在操作系统虚拟内存中，多级页表的页目录索引与页内偏移拆解仍易混淆，需要结合例题推演。',
    proposed_category: 'weakness',
    proposed_confidence: 0.9,
    merged_evidence_count: 4,
  }

  const overview: MemoryCompactionOverview = {
    proposals: [proposal],
    history: [
      {
        merge_group_id: 'mg_auto_1',
        compaction_type: 'dedupe',
        auto_applied: true,
        title: '去重学习时间偏好',
        reason: '两条完全等价的表述已自动精简。',
        resulting_memory_id: 210,
        resulting_value: '更偏好在晚上 20:00 后进行深度阅读与复盘。',
        merged_memories: [
          { id: 201, memory_key: 's1', memory_value: '习惯晚上 8 点后学习', category: 'study' },
          { id: 202, memory_key: 's2', memory_value: '偏好 20:00 之后深度阅读', category: 'study' },
        ],
        applied_at: '2026-11-12T13:00:00Z',
        reverted: false,
      },
    ],
    last_scanned_at: '2026-11-12T13:00:00Z',
  }

  it('renders diff preview, applies a proposal, and undoes a past merge', async () => {
    memoryApi.applyMemoryCompaction.mockResolvedValue({ ok: true, applied_count: 1, merge_group_ids: ['mg_2'] })
    memoryApi.undoMemoryCompaction.mockResolvedValue({ ok: true, merge_group_id: 'mg_auto_1', restored_ids: [201, 202] })
    const onMutated = vi.fn()
    const onScan = vi.fn()
    const scanSummary: MemoryCompactionScanResponse = {
      ...overview,
      scanned_memories: 18,
      auto_merged_groups: 1,
      pending_proposals: 1,
      reduced_entries: 2,
    }

    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <TooltipProvider>
            <MemoryCompactionPanel
              overview={overview}
              scanning={false}
              scanSummary={scanSummary}
              expanded
              onExpandedChange={vi.fn()}
              onScan={onScan}
              onMutated={onMutated}
            />
          </TooltipProvider>
        </QueryClientProvider>,
      )
    })

    expect(host.textContent).toContain('状态演进')
    expect(host.textContent).toContain('原条目（2 条）')
    expect(host.textContent).toContain('合并后核心表述')
    expect(host.textContent).toContain('手动锁定的记忆会自动跳过')
    expect(host.textContent).toContain('已扫描 18 条记忆')

    await act(async () => { findBtn('确认合并').click() })
    await settle()
    expect(memoryApi.applyMemoryCompaction).toHaveBeenCalledWith(['cp_1'])
    expect(onMutated).toHaveBeenCalledTimes(1)

    await act(async () => { findBtn('最近合并记录（可一键撤销）').click() })
    expect(host.textContent).toContain('后台自动合并')
    expect(host.textContent).toContain('更偏好在晚上 20:00 后进行深度阅读与复盘。')

    await act(async () => { findBtn('一键还原').click() })
    await settle()
    expect(memoryApi.undoMemoryCompaction).toHaveBeenCalledWith('mg_auto_1')
    expect(onMutated).toHaveBeenCalledTimes(2)
  })

  it('renders auto-abstracted cross-chapter preference with scope badge and supports narrowing scope', async () => {
    memoryApi.narrowMemoryCompaction.mockResolvedValue({
      ok: true,
      merge_group_id: 'mg_abstract_1',
      reverted: false,
      restored_ids: [],
      target_memory_id: 301,
      memory_value: '希望用 Mermaid 思维导图查看第二章知识点及已学/未学状态',
    })
    const onMutated = vi.fn()
    const abstractedOverview: MemoryCompactionOverview = {
      proposals: [],
      history: [{
        merge_group_id: 'mg_abstract_1',
        compaction_type: 'abstract',
        auto_applied: true,
        title: '章节思维导图与学习路线偏好',
        reason: '两条线索均体现章节可视化梳理习惯，已提炼为跨章节通用偏好。',
        resulting_memory_id: 301,
        resulting_value: '学习或梳理章节时，偏好使用 Mermaid 思维导图、知识框架图与学习路线，并标注已学/未学状态',
        merged_memories: [
          { id: 302, memory_key: 'p2', memory_value: '希望获得第二章思维导图、知识框架图与学习路线', category: 'preference' },
        ],
        original_memories: [
          { id: 301, memory_key: 'p1', memory_value: '希望用 Mermaid 思维导图查看第二章知识点及已学/未学状态', category: 'preference' },
          { id: 302, memory_key: 'p2', memory_value: '希望获得第二章思维导图、知识框架图与学习路线', category: 'preference' },
        ],
        generalized_scope: 'global',
        narrowed: false,
        can_narrow: true,
        applied_at: '2026-12-15T12:00:00Z',
        reverted: false,
      }],
      last_scanned_at: '2026-12-15T12:00:00Z',
    }
    const autoScanSummary: MemoryCompactionScanResponse = {
      scanned_memories: 10,
      auto_merged_groups: 1,
      auto_abstracted_groups: 1,
      pending_proposals: 0,
      reduced_entries: 1,
      ...abstractedOverview,
    }

    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <TooltipProvider>
            <MemoryCompactionPanel
              overview={abstractedOverview}
              scanning={false}
              scanSummary={autoScanSummary}
              expanded
              onExpandedChange={vi.fn()}
              onScan={vi.fn()}
              onMutated={onMutated}
            />
          </TooltipProvider>
        </QueryClientProvider>,
      )
    })

    expect(host.textContent).toContain('已自动整理 1 组 · 可撤销')
    expect(host.textContent).toContain('含 1 条规律提炼')
    expect(host.textContent).toContain('规律提炼')
    expect(host.textContent).toContain('适用全部章节')
    expect(host.textContent).toContain('希望用 Mermaid 思维导图查看第二章知识点及已学/未学状态')

    await act(async () => { findBtn('仅限原范围').click() })
    await settle()
    expect(memoryApi.narrowMemoryCompaction).toHaveBeenCalledWith('mg_abstract_1')
    expect(onMutated).toHaveBeenCalledTimes(1)
  })

  it('filters out raw JSON agent_feedback telemetry proposals and never exposes English field names in history', async () => {
    const rawFeedback = JSON.stringify({
      action_id: 'weakness_drill',
      action_type: 'practice',
      topic: '边界集 + 保留集',
      outcome: 'accepted',
      notes: '已创建任务：专项练习',
      recorded_at: '2026-12-26T03:06:10Z',
    })
    const dirtyOverview: MemoryCompactionOverview = {
      proposals: [
        {
          id: 'cp_dirty_json',
          compaction_type: 'dedupe',
          status: 'pending',
          auto_applied: false,
          title: '边界集与保留集需优先练习',
          reason: 'telemetry',
          target_memory_id: 530,
          source_memory_ids: [447, 530],
          proposed_key: 'agent_feedback_2026-12-26_weakness_drill',
          proposed_value: `${rawFeedback}; ${rawFeedback}`,
          proposed_category: 'agent_feedback',
          proposed_confidence: 0.85,
          merge_group_id: null,
          source_memories: [
            { id: 447, memory_key: 'agent_feedback_1', memory_value: rawFeedback, category: 'agent_feedback' },
            { id: 530, memory_key: 'agent_feedback_2', memory_value: rawFeedback, category: 'agent_feedback' },
          ],
          merged_evidence_count: 2,
          created_at: '2026-12-26T03:06:10Z',
          applied_at: null,
        },
      ],
      history: [
        {
          merge_group_id: 'mg_legacy_json',
          compaction_type: 'dedupe',
          auto_applied: true,
          title: '历史反馈记录',
          reason: 'legacy',
          resulting_memory_id: 530,
          resulting_value: `${rawFeedback}; ${rawFeedback}`,
          merged_memories: [
            { id: 447, memory_key: 'agent_feedback_1', memory_value: rawFeedback, category: 'agent_feedback' },
          ],
          original_memories: [
            { id: 447, memory_key: 'agent_feedback_1', memory_value: rawFeedback, category: 'agent_feedback' },
          ],
          applied_at: '2026-12-26T03:06:10Z',
          reverted: false,
        },
      ],
      last_scanned_at: '2026-12-26T03:06:10Z',
    }

    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <TooltipProvider>
            <MemoryCompactionPanel
              overview={dirtyOverview}
              scanning={false}
              scanSummary={null}
              expanded
              onExpandedChange={vi.fn()}
              onScan={vi.fn()}
              onMutated={vi.fn()}
            />
          </TooltipProvider>
        </QueryClientProvider>,
      )
    })

    expect(host.textContent).not.toContain('边界集与保留集需优先练习')
    expect(host.textContent).not.toContain('action_id')
    expect(host.textContent).not.toContain('recorded_at')
    await act(async () => { findBtn('最近合并记录（可一键撤销）').click() })
    expect(host.textContent).not.toContain('action_id')
    expect(host.textContent).not.toContain('recorded_at')
    expect(host.textContent).toContain('薄弱点专项练习')
  })

  it('degrades silently to null when compaction endpoint is unavailable', async () => {
    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <TooltipProvider>
            <MemoryCompactionPanel
              overview={null}
              scanning={false}
              scanSummary={null}
              expanded={false}
              onExpandedChange={vi.fn()}
              onScan={vi.fn()}
              onMutated={vi.fn()}
            />
          </TooltipProvider>
        </QueryClientProvider>,
      )
    })
    expect(host.textContent).toBe('')
  })
})

describe('CoachInsightsPanel', () => {
  it('renders cross-domain transfer bridge, launches GROW discussion with prefill, and handles observer checkup', async () => {
    const transferInsight: CoachMetacognitiveInsight = {
      id: 'ci_xdomain',
      pattern_type: 'cross_domain_transfer',
      pattern_label: '跨学科迁移',
      severity: 'gentle',
      title: '用 TCP 拥塞控制类比生物稳态负反馈',
      observation: '你在计算机网络里已掌握慢启动与拥塞避免，但在生理学稳态调节上容易漏掉延迟效应。',
      reflection_question: '如果把体感反馈延迟看作网络 RTT，它会如何影响稳态系统的震荡幅度？',
      quick_replies: ['RTT 越大越容易过冲', '帮我画个对照表'],
      evidence_refs: [{ type: 'note', id: 'n_7', label: 'TCP 拥塞控制笔记', route: '/notes' }],
      transfer_bridge: {
        source_domain: '计算机网络',
        source_concept: 'TCP 拥塞控制',
        source_material_title: '自顶向下方法第 3 章',
        target_domain: '生理学',
        target_concept: '负反馈稳态调节',
        shared_mechanism: '依据滞后反馈信号动态增减输出速率，使系统维持在目标区间。',
        key_difference: 'TCP 依赖丢包/ECN 离散事件降速，生物稳态常由连续激素浓度曲线调控。',
      },
      delivery_mode: 'silent_board',
      status: 'pending',
      created_at: '2026-11-12T12:00:00Z',
    }
    const discussedInsight: CoachMetacognitiveInsight = {
      id: 'ci_done',
      pattern_type: 'recurring_root_gap',
      pattern_label: '根因复发',
      severity: 'high',
      title: '条件概率贝叶斯展开反复卡壳',
      observation: '近两周在 3 道题中都漏掉了分母全概率归一化。',
      reflection_question: '你打算怎么在读题时先标出样本空间？',
      quick_replies: [],
      evidence_refs: [],
      delivery_mode: 'orb_whisper',
      status: 'discussed',
      conversation_id: 42,
      created_at: '2026-11-11T09:00:00Z',
    }

    coachApi.listCoachInsights.mockResolvedValue({
      items: [transferInsight, discussedInsight],
      last_awakened_at: '2026-11-12T12:05:00Z',
      silent_reflection_enabled: true,
    })
    coachApi.refreshCoachInsights.mockResolvedValue({
      ok: true,
      created: 0,
      items: [transferInsight, discussedInsight],
      no_blindspot_message: '近三天输入与复测比例均衡，暂无新的高危盲区。',
    })
    coachApi.respondToCoachInsight.mockResolvedValue({
      ok: true,
      id: 'ci_xdomain',
      status: 'discussed',
      conversation_id: 108,
      route: '/conversations/108',
      prefill_message: 'RTT 越大越容易过冲',
    })

    let currentRoute = ''
    function Probe() {
      const loc = useLocation()
      currentRoute = `${loc.pathname}${loc.search}`
      return null
    }

    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/memory?tab=insights']}>
          <QueryClientProvider client={client}>
            <TooltipProvider>
              <CoachInsightsPanel />
              <Probe />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    expect(host.textContent).toContain('教练旁观者洞察')
    expect(host.textContent).not.toContain('跨对话、错题、复测与番茄钟静默观察学习盲区')
    expect(host.textContent).toContain('TCP 拥塞控制')
    expect(host.textContent).toContain('负反馈稳态调节')
    expect(host.textContent).toContain('底层共通机制')
    expect(host.textContent).toContain('关键边界差异')
    expect(host.textContent).toContain('继续上次复盘对话')
    expect(host.textContent).not.toContain('TCP 拥塞控制笔记')
    expect(host.textContent).not.toContain('RTT 越大越容易过冲')

    await act(async () => { findBtn('重新体检').click() })
    await settle()
    expect(coachApi.refreshCoachInsights).toHaveBeenCalledTimes(1)
    expect(host.textContent).toContain('近三天输入与复测比例均衡，暂无新的高危盲区。')

    const input = host.querySelector<HTMLInputElement>('input[aria-label="回复教练反思问题"]')!
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
    await act(async () => {
      setter?.call(input, 'RTT 越大越容易过冲')
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => { findBtn('开启反思对话').click() })
    await settle()
    expect(coachApi.respondToCoachInsight).toHaveBeenCalledWith('ci_xdomain', {
      action: 'discuss',
      reply_text: 'RTT 越大越容易过冲',
    })
    expect(currentRoute).toBe('/conversations/108?ask=RTT+%E8%B6%8A%E5%A4%A7%E8%B6%8A%E5%AE%B9%E6%98%93%E8%BF%87%E5%86%B2')
  })

  it('shows clear background checkup empty state and supports batch deleting insights', async () => {
    coachApi.listCoachInsights.mockResolvedValue({
      items: [],
      last_awakened_at: '2026-12-10T22:22:58Z',
      silent_reflection_enabled: true,
    })

    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/memory?tab=insights']}>
          <QueryClientProvider client={client}>
            <TooltipProvider>
              <CoachInsightsPanel />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    expect(host.textContent).not.toContain('跨对话、错题、复测与番茄钟静默观察学习盲区')
    expect(host.textContent).toContain('最近一次后台体检')
    expect(host.textContent).toContain('暂未发现明显盲区')

    const insight: CoachMetacognitiveInsight = {
      id: 'ci_del_1',
      pattern_type: 'ai_observer',
      pattern_label: '策略校准',
      severity: 'gentle',
      title: '可删除的洞察',
      observation: '观察正文',
      reflection_question: '追问？',
      quick_replies: [],
      evidence_refs: [],
      transfer_bridge: null,
      delivery_mode: 'silent_board',
      status: 'pending',
      conversation_id: null,
      created_at: '2026-12-10T22:22:58Z',
      expires_at: null,
    }
    coachApi.listCoachInsights.mockResolvedValue({
      items: [insight],
      last_awakened_at: '2026-12-10T22:22:58Z',
      silent_reflection_enabled: true,
    })
    coachApi.batchDeleteCoachInsights.mockResolvedValue({
      ok: true,
      deleted_ids: ['ci_del_1'],
      deleted_count: 1,
    })

    await act(async () => {
      await client.invalidateQueries({ queryKey: ['coach', 'insights'] })
    })
    await settle()

    await act(async () => { findBtn('批量管理').click() })
    await settle()
    const selectAllBox = host.querySelector<HTMLButtonElement>('[role="checkbox"]')
    expect(selectAllBox).toBeTruthy()
    await act(async () => { selectAllBox!.click() })
    await settle()
    await act(async () => { findBtn('批量删除 (1)').click() })
    await settle()
    const confirmBtn = Array.from(document.body.querySelectorAll('button')).find(
      b => b.textContent?.trim() === '批量删除',
    )
    expect(confirmBtn).toBeTruthy()
    await act(async () => { confirmBtn!.click() })
    await settle()
    expect(coachApi.batchDeleteCoachInsights).toHaveBeenCalledWith(['ci_del_1'])
  })
})
