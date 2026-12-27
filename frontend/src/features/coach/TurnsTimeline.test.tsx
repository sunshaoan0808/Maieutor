import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { CoachTurn, UserTurn } from './Turns'
import type { TurnContext } from './useChatController'

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

it('renders only committed scenes in the coach reply and quotes the current geometry without sending', async () => {
  const block = {block_id:'d43eb08c-01a1-443a-820a-393070de37a0',version:1,kind:'teaching_demo',
    spec:{v:2,scene:'section',half:[1,1,1],normal:[1,1,1],t:-2}}
  let draft = ''
  const questionSets={userId:1,messageId:42,blocks:[block],onAppend:(text:string)=>{draft=text;return true}}
  const render=(streaming:boolean)=>act(async()=>root.render(<MemoryRouter><TooltipProvider>
    <CoachTurn conversationId={1} messageId={42} status="completed" streaming={streaming}
      content="平移截面，比较边长。" questionSets={questionSets} />
  </TooltipProvider></MemoryRouter>))
  await render(true)
  expect(host.querySelector('section[data-scene]')).toBeNull()
  await render(false)
  const card=host.querySelector<HTMLElement>('section[data-scene=section]')!
  expect(card.textContent).toContain('等边三角形')
  const move=(value:string)=>act(()=>{
    const slider=card.querySelector('input')!
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')!.set!.call(slider,value)
    slider.dispatchEvent(new Event('input',{bubbles:true}))
  })
  move('-0.5')
  expect(card.textContent).toContain('三条短边同时出现')
  expect(draft).toBe('')
  act(()=>Array.from(card.querySelectorAll('button')).find(b=>b.textContent?.includes('引用这一步'))!.click())
  move('0')
  expect(card.textContent).toContain('正六边形')
  expect(draft).toContain('t = -0.5')
  expect(draft).toContain('内角 120°')
})

it('renders interleaved thinking, intermediate text, tools, and final answer in exact chronological order without AI badge', async () => {
  const context: TurnContext = {
    memories: [],
    notes: [],
    web: [],
    materials: [],
    drafts: [],
    process: [
      { call_id: 'c1', tool: 'web_search', label: '查网页', status: 'ok', summary: '找到 6 条结果', duration_ms: 420 },
    ],
    timeline: [
      { type: 'thinking', id: 'th-1', text: '先判断需不需要联网查理财入门书单。', status: 'done' },
      { type: 'text', id: 'tx-1', text: '我先帮你联网查一下同类型的经典理财入门书。' },
      {
        type: 'tools',
        id: 'tl-1',
        steps: [
          { call_id: 'c1', tool: 'web_search', label: '查网页', status: 'ok', summary: '找到 6 条结果', duration_ms: 420 },
        ],
      },
      { type: 'text', id: 'tx-2', text: '如果只挑两本，我更建议《金钱心理学》+《好好赚钱》。' },
    ],
  }

  await act(async () => {
    root.render(
      <MemoryRouter>
        <TooltipProvider>
          <CoachTurn content="我先帮你联网查一下同类型的经典理财入门书。\n\n如果只挑两本，我更建议《金钱心理学》+《好好赚钱》。" context={context} />
        </TooltipProvider>
      </MemoryRouter>,
    )
  })

  const text = host.textContent || ''
  expect(text).not.toContain('AI')
  const thinkingPos = text.indexOf('思考')
  const introPos = text.indexOf('我先帮你联网查一下')
  const toolPos = text.indexOf('Agent 执行记录')
  const finalPos = text.indexOf('如果只挑两本')
  expect(thinkingPos).toBeGreaterThanOrEqual(0)
  expect(introPos).toBeGreaterThan(thinkingPos)
  expect(toolPos).toBeGreaterThan(introPos)
  expect(finalPos).toBeGreaterThan(toolPos)
})

it('places legacy tool execution before final answer text when no explicit timeline exists', async () => {
  const context: TurnContext = {
    memories: [],
    notes: [],
    web: [],
    materials: [],
    drafts: [],
    process: [
      { call_id: 'c1', tool: 'web_search', label: '查网页', status: 'ok', summary: '网页 6 条', duration_ms: 900 },
    ],
  }

  await act(async () => {
    root.render(
      <MemoryRouter>
        <TooltipProvider>
          <CoachTurn content="我联网查了一轮，推荐《金钱心理学》。" context={context} />
        </TooltipProvider>
      </MemoryRouter>,
    )
  })

  const text = host.textContent || ''
  const toolPos = text.indexOf('Agent 执行记录')
  const answerPos = text.indexOf('我联网查了一轮')
  expect(toolPos).toBeGreaterThanOrEqual(0)
  expect(answerPos).toBeGreaterThan(toolPos)
})

it('does not show running or waiting status once tool steps in a streaming turn have finished', async () => {
  const context: TurnContext = {
    memories: [],
    notes: [],
    web: [],
    materials: [],
    drafts: [],
    process: [
      { call_id: 'c1', tool: 'web_search', label: '查网页', status: 'ok', summary: '网页 6 条', duration_ms: 500 },
      { call_id: 'c2', tool: 'web_search', label: '查网页', status: 'ok', summary: '网页 5 条', duration_ms: 600 },
    ],
    timeline: [
      {
        type: 'tools',
        id: 'tl-1',
        steps: [
          { call_id: 'c1', tool: 'web_search', label: '查网页', status: 'ok', summary: '网页 6 条', duration_ms: 500 },
          { call_id: 'c2', tool: 'web_search', label: '查网页', status: 'ok', summary: '网页 5 条', duration_ms: 600 },
        ],
      },
      { type: 'text', id: 'tx-1', text: '我联网查了一轮。' },
    ],
    execution: { runId: 'r1', lastSeq: 8, status: 'running', phase: 'tool_execution', needsConfirmation: false },
  }

  await act(async () => {
    root.render(
      <MemoryRouter>
        <TooltipProvider>
          <CoachTurn content="我联网查了一轮。" streaming context={context} />
        </TooltipProvider>
      </MemoryRouter>,
    )
  })

  const text = host.textContent || ''
  expect(text).toContain('2/2 步完成')
  expect(text).toContain('Agent 执行记录')
  expect(text).not.toContain('Agent 工具执行中')
  expect(text).not.toContain('等待真实工具事件')
})

it('shows at most 3 consulted sources by default and toggles the rest via the ellipsis button', async () => {
  const context: TurnContext = {
    materials: [
      { id: 1, title: '生产级 AI Agent 架构与评测实战' },
    ],
    notes: [
      { id: 11, title: '睡眠架构与记忆重放', excerpt: '摘要 1' },
      { id: 12, title: '心智模型与知识迁移', excerpt: '摘要 2' },
    ],
    memories: [
      { id: 21, category: 'preference', value: '希望将20张英语卡片导入' },
      { id: 22, category: 'preference', value: '希望尝试通过非官方渠道查找' },
    ],
    web: [],
    process: [],
    drafts: [],
  }

  await act(async () => {
    root.render(
      <MemoryRouter>
        <TooltipProvider>
          <CoachTurn content="正文回复" context={context} />
        </TooltipProvider>
      </MemoryRouter>,
    )
  })

  expect(host.textContent).toContain('参考了')
  expect(host.textContent).toContain('生产级 AI Agent 架构与评测实战')
  expect(host.textContent).toContain('睡眠架构与记忆重放')
  expect(host.textContent).toContain('心智模型与知识迁移')
  expect(host.textContent).not.toContain('希望将20张英语卡片导入')
  expect(host.textContent).not.toContain('希望尝试通过非官方渠道查找')

  const moreBtn = host.querySelector<HTMLButtonElement>('button[aria-label="展开其余 2 项参考"]')!
  expect(moreBtn).toBeTruthy()
  expect(moreBtn.getAttribute('aria-expanded')).toBe('false')

  await act(async () => {
    moreBtn.click()
  })

  expect(host.textContent).toContain('希望将20张英语卡片导入')
  expect(host.textContent).toContain('希望尝试通过非官方渠道查找')
  const collapseBtn = host.querySelector<HTMLButtonElement>('button[aria-label="收起部分参考"]')!
  expect(collapseBtn).toBeTruthy()
  expect(collapseBtn.getAttribute('aria-expanded')).toBe('true')

  await act(async () => {
    collapseBtn.click()
  })

  expect(host.textContent).not.toContain('希望将20张英语卡片导入')
})

it('renders interleaved agent steps and prose without horizontal segmentDivider lines', async () => {
  const context: TurnContext = {
    memories: [],
    notes: [],
    web: [],
    materials: [],
    process: [],
    drafts: [],
    timeline: [
      { id: 't1', type: 'text', text: '先查看目录结构。' },
      { id: 'tools1', type: 'tools', steps: [{ call_id: 'c1', tool: 'read_material', label: '读取资料', status: 'done' }] },
      { id: 't2', type: 'text', text: '继续往下翻。' },
    ],
  }

  await act(async () => {
    root.render(
      <MemoryRouter>
        <TooltipProvider>
          <CoachTurn content="先查看目录结构。\n\n继续往下翻。" context={context} />
        </TooltipProvider>
      </MemoryRouter>,
    )
  })

  expect(host.textContent).toContain('先查看目录结构。')
  expect(host.textContent).toContain('继续往下翻。')
  expect(host.querySelector('[class*="segmentDivider"]')).toBeNull()
})

it('resends an unchanged user message when submitted from inline edit mode (acts as retry)', async () => {
  const onEdit = vi.fn()
  await act(async () => {
    root.render(
      <MemoryRouter>
        <TooltipProvider>
          <UserTurn message={{ role: 'user', content: '帮我重新画一下整本书的思维导图' }} onEdit={onEdit} />
        </TooltipProvider>
      </MemoryRouter>,
    )
  })

  const editBtn = host.querySelector<HTMLButtonElement>('button[aria-label="编辑并从这里重新提问"]')!
  expect(editBtn).toBeTruthy()
  await act(async () => { editBtn.click() })

  const submitBtn = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('从这里重新提问'))!
  expect(submitBtn).toBeTruthy()
  expect(submitBtn.disabled).toBe(false)
  await act(async () => { submitBtn.click() })

  expect(onEdit).toHaveBeenCalledTimes(1)
  expect(onEdit).toHaveBeenCalledWith('帮我重新画一下整本书的思维导图')
})

it('keeps unified Antigravity work tray collapsed by default even while working (with live status on header), ignores whitespace text splits, and expands only on manual click', async () => {
  const workingCtx: TurnContext = {
    memories: [],
    notes: [],
    web: [],
    materials: [],
    drafts: [],
    startedAt: Date.now() - 8000,
    actionProgress: '正在生成「生成交互思维导图」（已生成 2.4 KB）…',
    process: [
      { call_id: 'c1', tool: 'read_material', label: '读资料原文', status: 'ok', summary: '资料内容：第1章', duration_ms: 120 },
      { call_id: 'c2', tool: 'read_material', label: '读资料原文', status: 'error', summary: '未找到该编号的资料或章节（可能已删除或编号不存在）。', duration_ms: 1 },
    ],
    timeline: [
      { type: 'text', id: 'ws-0', text: ' ' },
      { type: 'thinking', id: 'th-1', text: '先检查前言目录划分。', status: 'done' },
      { type: 'text', id: 'ws-1', text: '\n\n ' },
      {
        type: 'tools',
        id: 'tl-1',
        steps: [
          { call_id: 'c1', tool: 'read_material', label: '读资料原文', status: 'ok', summary: '资料内容：第1章', duration_ms: 120 },
          { call_id: 'c2', tool: 'read_material', label: '读资料原文', status: 'error', summary: '未找到该编号的资料或章节（可能已删除或编号不存在）。', duration_ms: 1 },
        ],
      },
      { type: 'thinking', id: 'th-2', text: '已经拿到十章目录，接下来组织交互思维导图结构。', status: 'running' },
    ],
  }

  await act(async () => {
    root.render(
      <MemoryRouter>
        <TooltipProvider>
          <CoachTurn content="" streaming context={workingCtx} />
        </TooltipProvider>
      </MemoryRouter>,
    )
  })

  const toggleBefore = host.querySelector<HTMLButtonElement>('section[aria-label="思考与工具执行过程"] button[aria-expanded]')!
  expect(toggleBefore).toBeTruthy()
  // Default collapsed unless user explicitly clicks
  expect(toggleBefore.getAttribute('aria-expanded')).toBe('false')
  // Live progress is still surfaced cleanly on the compact single-line header
  expect(toggleBefore.textContent).toContain('正在生成「生成交互思维导图」（已生成 2.4 KB）…')

  // Completed turn with partial miss (1/2) does not alarmingly claim "执行失败"
  const answeredCtx: TurnContext = {
    ...workingCtx,
    actionProgress: undefined,
    elapsedMs: 12000,
    timeline: [
      ...workingCtx.timeline!.slice(0, 4),
      { type: 'thinking', id: 'th-2', text: '已经拿到十章目录，接下来组织交互思维导图结构。', status: 'done' },
      { type: 'text', id: 'tx-final', text: '这是最终整理好的全书知识导图说明。' },
    ],
  }

  await act(async () => {
    root.render(
      <MemoryRouter>
        <TooltipProvider>
          <CoachTurn content="这是最终整理好的全书知识导图说明。" status="completed" context={answeredCtx} />
        </TooltipProvider>
      </MemoryRouter>,
    )
  })

  const toggleAfter = host.querySelector<HTMLButtonElement>('section[aria-label="思考与工具执行过程"] button[aria-expanded]')!
  expect(toggleAfter.getAttribute('aria-expanded')).toBe('false')
  expect(toggleAfter.textContent).toContain('已工作 12s')
  expect(toggleAfter.textContent).toContain('Agent 执行记录')
  expect(toggleAfter.textContent).not.toContain('执行失败')
  expect(host.textContent).toContain('这是最终整理好的全书知识导图说明。')

  // User clicks header -> expands smoothly to inspect full thinking + tool details
  await act(async () => { toggleAfter.click() })
  expect(toggleAfter.getAttribute('aria-expanded')).toBe('true')
  expect(host.textContent).toContain('已经拿到十章目录，接下来组织交互思维导图结构。')
})

it('renders inline retry variant pager beside regenerate and switches between 2/2 and 1/2', async () => {
  const v1 = { id: 101, variant_index: 1, is_active: false, content: '第一版回答', status: 'completed' as const }
  const v2 = { id: 102, variant_index: 2, is_active: true, content: '第二版回答', status: 'completed' as const }
  const onSelectVariant = vi.fn()
  const onRegenerate = vi.fn()

  await act(async () => {
    root.render(
      <MemoryRouter>
        <TooltipProvider>
          <CoachTurn
            messageId={v2.id}
            content={v2.content}
            status="completed"
            variants={[v1, v2]}
            variantIndex={v2.variant_index}
            onRegenerate={onRegenerate}
            onSelectVariant={onSelectVariant}
          />
        </TooltipProvider>
      </MemoryRouter>,
    )
  })

  const pager = host.querySelector<HTMLElement>('[role="group"][aria-label="切换回答版本"]')!
  expect(pager).toBeTruthy()
  expect(pager.textContent).toContain('2 / 2')

  const prevBtn = host.querySelector<HTMLButtonElement>('button[aria-label="查看上一版回答"]')!
  const nextBtn = host.querySelector<HTMLButtonElement>('button[aria-label="查看下一版回答"]')!
  expect(prevBtn).toBeTruthy()
  expect(nextBtn).toBeTruthy()
  expect(prevBtn.disabled).toBe(false)
  expect(nextBtn.disabled).toBe(true)

  await act(async () => { prevBtn.click() })
  expect(onSelectVariant).toHaveBeenCalledTimes(1)
  expect(onSelectVariant).toHaveBeenCalledWith(v1.id)

  // Re-render on 1 / 2
  onSelectVariant.mockClear()
  await act(async () => {
    root.render(
      <MemoryRouter>
        <TooltipProvider>
          <CoachTurn
            messageId={v1.id}
            content={v1.content}
            status="completed"
            variants={[{ ...v1, is_active: true }, { ...v2, is_active: false }]}
            variantIndex={v1.variant_index}
            onRegenerate={onRegenerate}
            onSelectVariant={onSelectVariant}
          />
        </TooltipProvider>
      </MemoryRouter>,
    )
  })

  expect(host.querySelector<HTMLElement>('[role="group"][aria-label="切换回答版本"]')!.textContent).toContain('1 / 2')
  const prevBtn1 = host.querySelector<HTMLButtonElement>('button[aria-label="查看上一版回答"]')!
  const nextBtn1 = host.querySelector<HTMLButtonElement>('button[aria-label="查看下一版回答"]')!
  expect(prevBtn1.disabled).toBe(true)
  expect(nextBtn1.disabled).toBe(false)

  await act(async () => { nextBtn1.click() })
  expect(onSelectVariant).toHaveBeenCalledTimes(1)
  expect(onSelectVariant).toHaveBeenCalledWith(v2.id)
})
