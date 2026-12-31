import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { WrongQuestionsPage } from './WrongQuestionsPage'
import { TooltipProvider } from '../../ui'
import type { WrongQuestionItem } from '../../services/wrongQuestionApi'

const item: WrongQuestionItem = {
  id: 7,
  question_id: 7,
  content: 'KV Cache 为什么要分页？',
  question_type: 'short_answer',
  answer: '为了减少碎片',
  explanation: '把块级管理想成了字节级',
  difficulty: 3,
  chapter_id: null,
  chapter_title: '',
  wrong_count: 2,
  mastery_status: 'partial',
  review_count: 1,
  knowledge_point: 'KV Cache',
  error_type: '概念混淆',
  tags: '推理,显存',
  tags_source: 'auto',
  next_review_at: null,
  last_wrong_at: null,
  created_at: '2026-12-01T00:00:00Z',
}

const updateWrongQuestion = vi.fn()
const listWrongQuestions = vi.fn()

vi.mock('../../services/wrongQuestionApi', async () => {
  const actual = await vi.importActual<typeof import('../../services/wrongQuestionApi')>(
    '../../services/wrongQuestionApi',
  )
  return {
    ...actual,
    listWrongQuestions: (...args: unknown[]) => listWrongQuestions(...args),
    updateWrongQuestion: (...args: unknown[]) => updateWrongQuestion(...args),
    autoTagWrongQuestion: vi.fn(),
    retractWrongQuestion: vi.fn(),
    reviewWrongQuestion: vi.fn(),
    beginWrongQuestionReview: vi.fn(),
    createWrongQuestion: vi.fn(),
    deleteWrongQuestion: vi.fn(),
  }
})
vi.mock('../../services/ankiApi', () => ({ createAnkiCard: vi.fn() }))

let host: HTMLDivElement
let root: Root
let client: QueryClient

async function settle() {
  await act(async () => {
    await new Promise(r => setTimeout(r, 30))
  })
}
async function render() {
  act(() =>
    root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <TooltipProvider>
            <WrongQuestionsPage />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  )
  await settle()
}
async function clickText(text: string) {
  const button = [...document.querySelectorAll('button')].find(b => b.textContent?.trim() === text)
  expect(button, `button ${text}`).toBeTruthy()
  await act(async () => button!.click())
  await settle()
}
function pointerDown(element: Element) {
  element.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, button: 0 }))
}
async function openMenu(label: string) {
  const button = document.querySelector(`button[aria-label="${label}"]`) as HTMLButtonElement | null
  expect(button, `button aria-label=${label}`).toBeTruthy()
  await act(async () => {
    // Radix 的菜单触发器监听 pointerdown，jsdom 里 .click() 不会打开菜单
    pointerDown(button!)
  })
  await settle()
}
async function selectMenuItem(text: string) {
  const node = [...document.querySelectorAll('[role="menuitem"]')].find(n =>
    n.textContent?.includes(text),
  )
  expect(node, `menuitem ${text}`).toBeTruthy()
  await act(async () => {
    pointerDown(node!)
    node!.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, button: 0 }))
    node!.dispatchEvent(new MouseEvent('click', { bubbles: true, button: 0 }))
  })
  await settle()
}
function fill(id: string, value: string) {
  const element = document.getElementById(id) as HTMLInputElement
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(element, value)
    element.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  listWrongQuestions.mockResolvedValue([item])
  updateWrongQuestion.mockReset()
  updateWrongQuestion.mockImplementation(async (_id: number, body: Partial<WrongQuestionItem>) => ({
    ...item,
    ...body,
    tags_source: 'manual',
  }))
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('locks a manual classification edit from the row menu', async () => {
  await render()
  expect(host.textContent).toContain('KV Cache 为什么要分页？')

  await openMenu('更多操作')
  await selectMenuItem('编辑分类与标签')

  const kp = document.getElementById('edit-wq-kp') as HTMLInputElement
  expect(kp.value).toBe('KV Cache')
  expect((document.getElementById('edit-wq-tags') as HTMLInputElement).value).toBe('推理,显存')

  fill('edit-wq-kp', 'KV Cache 分页')
  fill('edit-wq-tags', '推理，显存，前缀缓存')
  await settle()

  await clickText('保存分类')

  expect(updateWrongQuestion).toHaveBeenCalledTimes(1)
  expect(updateWrongQuestion.mock.calls[0][0]).toBe(7)
  expect(updateWrongQuestion.mock.calls[0][1]).toEqual({
    knowledge_point: 'KV Cache 分页',
    error_type: '概念混淆',
    tags: '推理，显存，前缀缓存',
  })
  // 保存后弹窗关闭，列表回到原视图
  expect(document.getElementById('edit-wq-kp')).toBeNull()
})
