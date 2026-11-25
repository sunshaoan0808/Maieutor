import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ConceptConnectionPractice } from './ConceptConnectionPractice'

const api = vi.hoisted(() => ({
  start: vi.fn(),
  submit: vi.fn(),
  undo: vi.fn(),
}))
vi.mock('../../services/conceptConnectionPracticeApi', () => ({
  startConnectionPractice: api.start,
  submitConnectionPractice: api.submit,
  undoConnectionPractice: api.undo,
}))

let host: HTMLDivElement
let root: Root
const sample = {
  available: true,
  edge_id: 42,
  mode: 'cloze',
  target: { id: 6, name: '贝叶斯定理' },
  prerequisite: { id: 5, name: '条件概率' },
  prompt: '学习「贝叶斯定理」之前，建议先理解的先修概念是 ______。',
  reference: '「条件概率」是「贝叶斯定理」的已确认先修知识。',
  evidence: [{ kind: 'note', id: 17, title: '先修公式笔记' }],
  is_mastery_evidence: false,
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  api.start.mockReset()
  api.submit.mockReset()
  api.undo.mockReset()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

async function render(text = '今天学习贝叶斯定理', onNavigate?: (path: string) => void) {
  await act(async () => root.render(<ConceptConnectionPractice text={text} onNavigate={onNavigate} />))
}
async function click(label: string) {
  const button = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === label)
  expect(button, `missing button: ${label}`).toBeTruthy()
  await act(async () => { button!.click() })
}
async function setAnswer(value: string) {
  const input = host.querySelector('textarea')!
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setter.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

it('requires a sourced confirmed relationship and does not offer fake examples', async () => {
  api.start.mockResolvedValue({ available: false, reason: '没有已确认关系证据' })
  await render()
  await click('基于当前内容生成一条')
  expect(api.start).toHaveBeenCalledWith('今天学习贝叶斯定理', 'explain')
  expect(host.textContent).toContain('没有已确认关系证据')
  expect(host.textContent).not.toContain('本次回答符合')
})

it('always explains why a grounded exercise is unavailable and links to real study sources', async () => {
  const navigate = vi.fn()
  api.start.mockResolvedValue({ available: false, reason: '没有找到带有学习来源的已确认先修关系，因此不生成练习，也不自动创建知识边。' })
  await render('贝叶斯定理', navigate)
  expect(host.textContent).toContain('练一次知识连接')
  await click('基于当前内容生成一条')
  expect(host.textContent).toContain('不生成练习')
  expect(host.textContent).toContain('先到知识图谱确认先修关系')
  await click('查看知识图谱')
  expect(navigate).toHaveBeenCalledWith('/graph')
  await click('打开学习笔记')
  expect(navigate).toHaveBeenCalledWith('/notes')
})

it('shows a single sourced explanation and permits a cloze mode', async () => {
  api.start.mockResolvedValue(sample)
  await render()
  await click('填空回忆')
  await click('基于当前内容生成一条')
  expect(api.start).toHaveBeenCalledWith('今天学习贝叶斯定理', 'cloze')
  expect(host.textContent).toContain('先修公式笔记')
  expect(host.textContent).toContain('贝叶斯定理')
  expect(host.querySelector('textarea')).toBeTruthy()
  expect(host.textContent).toContain('不改变掌握度')
})

it('allows opt-in AI checking, never says a response proves mastery, and supports undo', async () => {
  api.start.mockResolvedValue(sample)
  api.submit.mockResolvedValue({
    event_id: 10, edge_id: 42, mode: 'cloze', answer: '条件概率',
    verdict: 'correct', feedback: '本次概念名称匹配',
    reference: sample.reference, ai_used: false, revoked: false,
    count_for_mastery: false,
  })
  api.undo.mockResolvedValue(undefined)
  await render()
  await click('填空回忆')
  await click('基于当前内容生成一条')
  await setAnswer('条件概率')
  await click('只对照参考答案')
  expect(api.submit).toHaveBeenCalledWith(expect.objectContaining({
    edge_id: 42, mode: 'cloze', answer: '条件概率', use_ai: false,
    attempt_id: expect.any(String),
  }))
  expect(host.textContent).toContain('这不是对概念掌握度')
  await click('撤销本次记录')
  expect(api.undo).toHaveBeenCalledWith(expect.any(String))
  expect(host.textContent).not.toContain('本次概念名称匹配')
})
