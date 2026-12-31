import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  importRoadmapCanvas: vi.fn(), createRoadmapDraft: vi.fn(),
  editRoadmapCanvas: vi.fn(), getRoadmapDraft: vi.fn(), getPendingRoadmapDraft: vi.fn(),
  confirmRoadmapDraft: vi.fn(), suggestRoadmapNodeEdit: vi.fn(),
}))
vi.mock('../../services/learningRoadmapApi', () => api)
import { RoadmapCanvas } from './RoadmapCanvas'
import type { LearningRoadmap } from '../../services/learningRoadmapApi'

const node = {
  key: 'node-1', title: 'Tool Calling', why: '练习工具调用', status: 'needs_diagnosis',
  status_label: '待诊断', assessment_criteria: '独立写测试', required: true,
  evidence: [], evidence_counts: { direct: 0 }, review_due: false,
}
const suggestion = {
  draft_id: 12, revision: 1, node_key: 'node-1', applied: false, status: 'suggested',
  reason: '改进测试标准',
  suggested: { title: 'Tool Calling', why: '真实工程验证', assessment_criteria: '覆盖超时与权限错误' },
}
const draft = {
  id: 12, goal_id: 4, version: 2, revision: 1, status: 'draft',
  preview_hash: 'a'.repeat(64),
  route: { direction: { key: 'ai_application', title: 'AI 应用开发' },
    stages: [{ key: 'stage-1', title: 'Agent 基础', objective: '实现 Agent',
      exit_criteria: '通过综合测试', nodes: [node] }] },
  diff: { direction_changed: false, added_node_keys: ['node-1'], removed_node_keys: [], order_changed: false },
}
const roadmap = {
  goal: { id: 4, title: 'AI 应用开发' },
  goal_options: [{ id: 4, title: 'AI 应用开发', direction_key: 'ai_application' }],
} as unknown as LearningRoadmap
let host: HTMLDivElement
let root: Root
const confirmed = vi.fn()
const onDraft = vi.fn()
const onClose = vi.fn()

async function flush() { await act(async () => { await new Promise(resolve => setTimeout(resolve, 45)) }) }
function findButton(text: string): HTMLButtonElement {
  const value = [...document.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.includes(text))
  if (!value) throw Error('Missing button: ' + text)
  return value
}
async function render(props: { initialImport?: string; initialDraftId?: number } = {}) {
  await act(async () => root.render(<RoadmapCanvas roadmap={roadmap} onClose={onClose}
    onDraft={onDraft} onConfirmed={confirmed} {...props}/>))
}
async function enter(control: HTMLInputElement | HTMLTextAreaElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(control), 'value')!.set!.call(control, value)
    control.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
async function openNode() {
  await render({ initialDraftId: 12 })
  await act(async () => { host.querySelector<HTMLButtonElement>('button[aria-label="编辑节点：Tool Calling"]')!.click() })
  await enter(host.querySelector<HTMLInputElement>('input[placeholder*="验收标准"]')!, '改成实战测试')
  const [why, criteria] = host.querySelectorAll('textarea')
  return { title: host.querySelector<HTMLInputElement>('input[maxlength="200"]')!, why, criteria }
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  api.importRoadmapCanvas.mockResolvedValue(draft)
  api.createRoadmapDraft.mockResolvedValue(draft)
  api.getRoadmapDraft.mockResolvedValue(draft)
  api.getPendingRoadmapDraft.mockResolvedValue(null)
  api.editRoadmapCanvas.mockResolvedValue({ ...draft, revision: 2, preview_hash: 'b'.repeat(64) })
  api.suggestRoadmapNodeEdit.mockResolvedValue(suggestion)
  api.confirmRoadmapDraft.mockResolvedValue({ ...draft, status: 'active' })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => { await act(async () => root.unmount()); host.remove() })

it('imports external ChatGPT content into editable cards without auto-publishing', async () => {
  const text = '## 阶段一：Agent 基础\n- Tool Calling'
  await render({ initialImport: text })
  await act(async () => { findButton('解析并预览路线').click() })
  await flush()
  expect(api.importRoadmapCanvas).toHaveBeenCalledWith(4, text, 'auto', false)
  expect(host.textContent).toContain('Agent 基础')
  expect(host.textContent).toContain('Tool Calling')
  expect(host.textContent).toContain('尚未应用到正式路线')
  expect(api.confirmRoadmapDraft).not.toHaveBeenCalled()
  await act(async () => { host.querySelector<HTMLButtonElement>('button[aria-label="编辑节点：Tool Calling"]')!.click() })
  expect(host.textContent).toContain('保存该卡片')
  await act(async () => { findButton('保存该卡片').click() })
  await flush()
  expect(api.editRoadmapCanvas).toHaveBeenCalledWith(12, 1, expect.objectContaining({
    action: 'node_edit', node_key: 'node-1',
  }))
  expect(api.confirmRoadmapDraft).not.toHaveBeenCalled()
})

it('offers to resume a persisted draft without reimporting a full route', async () => {
  api.getPendingRoadmapDraft.mockResolvedValue(draft)
  await render()
  await flush()
  expect(api.getPendingRoadmapDraft).toHaveBeenCalledWith(4)
  expect(host.textContent).toContain('未完成的路线草案')
  await act(async () => { findButton('继续编辑上次的草案').click() })
  expect(host.textContent).toContain('Agent 基础')
  expect(api.importRoadmapCanvas).not.toHaveBeenCalled()
  expect(onDraft).toHaveBeenCalledWith(12)
})

it('restores an in-progress draft and previews node AI suggestion locally without saving', async () => {
  await render({ initialDraftId: 12 })
  await flush()
  expect(api.getRoadmapDraft).toHaveBeenCalledWith(12)
  await act(async () => { host.querySelector<HTMLButtonElement>('button[aria-label="编辑节点：Tool Calling"]')!.click() })
  expect(host.textContent).toContain('让 AI 只修改这张卡片')
  expect(api.editRoadmapCanvas).not.toHaveBeenCalled()
})

it.each([
  { response: { status: 'not_generated', suggested: null }, message: '未生成' },
  { response: { status: 'unchanged', suggested: null }, message: '无变化' },
  { response: { suggested: node }, message: '无变化' },
  { response: { draft_id: 99 }, message: '未生成' },
  { response: { revision: 2 }, message: '未生成' },
  { response: { node_key: 'wrong-node' }, message: '未生成' },
])('retains manual edits and the last usable preview for $response', async ({ response, message }) => {
  const { title, criteria } = await openNode()
  await act(async () => { findButton('生成局部建议').click() })
  expect(criteria.value).toBe(suggestion.suggested.assessment_criteria)
  await enter(title, '手写标题')
  api.suggestRoadmapNodeEdit.mockResolvedValueOnce({ ...suggestion, ...response })
  await act(async () => { findButton('生成局部建议').click() })
  expect(host.querySelector('[role="status"]')?.textContent).toContain(message)
  expect(host.textContent).not.toContain(suggestion.reason)
  expect(title.value).toBe('手写标题')
  expect(criteria.value).toBe(suggestion.suggested.assessment_criteria)
  expect(api.editRoadmapCanvas).not.toHaveBeenCalled()
})

it('protects manual fields before and during generation and saves only on request', async () => {
  const { title, why, criteria } = await openNode()
  await enter(title, '手写标题')
  let resolve!: (response: typeof suggestion) => void
  api.suggestRoadmapNodeEdit.mockReturnValueOnce(new Promise(done => { resolve = done }))
  await act(async () => { findButton('生成局部建议').click() })
  await enter(why, '等待时输入的说明')
  await act(async () => { resolve({ ...suggestion, suggested: { ...suggestion.suggested, title: '模型标题' } }) })
  expect(title.value).toBe('手写标题')
  expect(why.value).toBe('等待时输入的说明')
  expect(criteria.value).toBe(suggestion.suggested.assessment_criteria)
  expect(host.textContent).toContain('已保留手动修改')
  expect(host.textContent).toContain('尚未保存')
  expect(api.editRoadmapCanvas).not.toHaveBeenCalled()
  await act(async () => { findButton('保存该卡片').click() })
  expect(api.editRoadmapCanvas).toHaveBeenCalledWith(12, 1, {
    action: 'node_edit', node_key: node.key, title: '手写标题', why: '等待时输入的说明',
    assessment_criteria: suggestion.suggested.assessment_criteria, required: true,
  })
  expect(api.confirmRoadmapDraft).not.toHaveBeenCalled()
})

it('reports no change if every suggested change would overwrite a manual edit', async () => {
  const { why, criteria } = await openNode()
  await enter(why, '自己写的说明')
  await enter(criteria, '')
  await act(async () => { findButton('生成局部建议').click() })
  expect(why.value).toBe('自己写的说明')
  expect(criteria.value).toBe('')
  expect(host.querySelector('[role="status"]')?.textContent).toContain('无变化')
  expect(host.textContent).not.toContain(suggestion.reason)
  expect(api.editRoadmapCanvas).not.toHaveBeenCalled()
})

it('resets aiInstruction, aiNote, and error when switching edited nodes and marks all buttons type="button"', async () => {
  const twoNodeDraft = {
    ...draft,
    route: {
      ...draft.route,
      stages: [{
        ...draft.route.stages[0],
        nodes: [
          node,
          { ...node, key: 'node-2', title: 'Checkpoint 持久化', why: '断点续跑' },
        ],
      }],
    },
  }
  api.getRoadmapDraft.mockResolvedValue(twoNodeDraft)
  await render({ initialDraftId: 12 })
  await flush()

  // Every rendered button inside RoadmapCanvas has explicit type="button"
  const buttons = [...host.querySelectorAll<HTMLButtonElement>('button')]
  expect(buttons.length).toBeGreaterThan(0)
  for (const btn of buttons) {
    expect(btn.getAttribute('type')).toBe('button')
  }

  // Edit first node, enter AI instruction, and trigger AI suggestion + error
  await act(async () => {
    host.querySelector<HTMLButtonElement>('button[aria-label="编辑节点：Tool Calling"]')!.click()
  })
  const aiInput = host.querySelector<HTMLInputElement>('input[placeholder*="验收标准"]')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(aiInput, '改成实战测试')
    aiInput.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    findButton('生成局部建议').click()
  })
  await flush()
  expect(host.textContent).toContain('改进测试标准')

  api.suggestRoadmapNodeEdit.mockRejectedValueOnce(new Error('模拟局部建议失败'))
  await act(async () => {
    findButton('生成局部建议').click()
  })
  await flush()
  expect(host.textContent).toContain('模拟局部建议失败')

  // Switch to editing the second node: aiInstruction, aiNote, and error must all reset
  await act(async () => {
    host.querySelector<HTMLButtonElement>('button[aria-label="编辑节点：Checkpoint 持久化"]')!.click()
  })
  const nextAiInput = host.querySelector<HTMLInputElement>('input[placeholder*="验收标准"]')!
  expect(nextAiInput.value).toBe('')
  expect(host.textContent).not.toContain('改进测试标准')
  expect(host.textContent).not.toContain('模拟局部建议失败')
})
