import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LessonTutorCard } from './LessonTutorCard'
import { type LessonTutorState } from './lessonTutorApi'

const mocks = vi.hoisted(() => ({
  getLessonTutor: vi.fn(),
  postLessonTutorAction: vi.fn(),
}))

vi.mock('./lessonTutorApi', () => ({
  getLessonTutor: mocks.getLessonTutor,
  postLessonTutorAction: mocks.postLessonTutorAction,
}))

vi.mock('../../app/shell/shellStore', () => ({
  usePageChrome: () => {},
}))

// 基础空态响应
const idleState = {
  chapter_id: 10,
  status: 'idle' as const,
  step: 1,
  total_steps: 3,
  question: null,
  turns: [],
  today_tokens: 0,
}

// 第 1 步：explain + question
const step1State = {
  chapter_id: 10,
  status: 'awaiting_answer' as const,
  step: 1,
  total_steps: 3,
  question: '刮刀角度调大时，锡膏量会怎样变化？',
  turns: [
    { id: 1, role: 'assistant' as const, kind: 'explain' as const, content: '刮刀角度是印刷时刮刀与钢网的夹角，直接影响锡膏下压量。', verdict: null, step: 1, created_at: '2026-12-15T10:00:00Z' },
    { id: 2, role: 'assistant' as const, kind: 'question' as const, content: '刮刀角度调大时，锡膏量会怎样变化？', verdict: null, step: 1, created_at: '2026-12-15T10:00:01Z' },
  ],
  today_tokens: 120,
}

// 第 1 步 pass 后：feedback + 第 2 步 explain + question
const step2State = {
  chapter_id: 10,
  status: 'awaiting_answer' as const,
  step: 2,
  total_steps: 3,
  question: '锡膏黏度偏高会导致什么缺陷？',
  turns: [
    { id: 1, role: 'assistant' as const, kind: 'explain' as const, content: '刮刀角度是印刷时刮刀与钢网的夹角，直接影响锡膏下压量。', verdict: null, step: 1, created_at: '2026-12-15T10:00:00Z' },
    { id: 2, role: 'assistant' as const, kind: 'question' as const, content: '刮刀角度调大时，锡膏量会怎样变化？', verdict: null, step: 1, created_at: '2026-12-15T10:00:01Z' },
    { id: 3, role: 'user' as const, kind: 'answer' as const, content: '角度大锡膏少，角度小锡膏多。', verdict: null, step: 1, created_at: '2026-12-15T10:00:10Z' },
    { id: 4, role: 'assistant' as const, kind: 'feedback' as const, content: '对。角度大锡膏下压少，角度小则多。', verdict: 'pass' as const, step: 1, created_at: '2026-12-15T10:00:11Z' },
    { id: 5, role: 'assistant' as const, kind: 'explain' as const, content: '锡膏黏度决定脱模时锡膏能否完整保留在焊盘上。', verdict: null, step: 2, created_at: '2026-12-15T10:00:12Z' },
    { id: 6, role: 'assistant' as const, kind: 'question' as const, content: '锡膏黏度偏高会导致什么缺陷？', verdict: null, step: 2, created_at: '2026-12-15T10:00:13Z' },
  ],
  today_tokens: 280,
}

// completed 态
const completedState = {
  chapter_id: 10,
  status: 'completed' as const,
  step: 3,
  total_steps: 3,
  question: null,
  turns: [
    { id: 1, role: 'assistant' as const, kind: 'explain' as const, content: '刮刀角度是印刷时刮刀与钢网的夹角。', verdict: null, step: 1, created_at: '2026-12-15T10:00:00Z' },
    { id: 2, role: 'assistant' as const, kind: 'question' as const, content: '刮刀角度调大时，锡膏量会怎样变化？', verdict: null, step: 1, created_at: '2026-12-15T10:00:01Z' },
    { id: 3, role: 'user' as const, kind: 'answer' as const, content: '角度大锡膏少，角度小锡膏多。', verdict: null, step: 1, created_at: '2026-12-15T10:00:10Z' },
    { id: 4, role: 'assistant' as const, kind: 'feedback' as const, content: '对。角度大锡膏下压少，角度小则多。', verdict: 'pass' as const, step: 1, created_at: '2026-12-15T10:00:11Z' },
    { id: 5, role: 'assistant' as const, kind: 'explain' as const, content: '锡膏黏度决定脱模时锡膏能否完整保留在焊盘上。', verdict: null, step: 2, created_at: '2026-12-15T10:00:12Z' },
    { id: 6, role: 'assistant' as const, kind: 'question' as const, content: '锡膏黏度偏高会导致什么缺陷？', verdict: null, step: 2, created_at: '2026-12-15T10:00:13Z' },
    { id: 7, role: 'user' as const, kind: 'answer' as const, content: '黏度高脱模差，易漏印、塌坍。', verdict: null, step: 2, created_at: '2026-12-15T10:00:20Z' },
    { id: 8, role: 'assistant' as const, kind: 'feedback' as const, content: '正确。高黏度导致脱模不全，易漏印。', verdict: 'pass' as const, step: 2, created_at: '2026-12-15T10:00:21Z' },
    { id: 9, role: 'assistant' as const, kind: 'explain' as const, content: '回流曲线四段温控制焊点成形与可靠性。', verdict: null, step: 3, created_at: '2026-12-15T10:00:22Z' },
    { id: 10, role: 'assistant' as const, kind: 'question' as const, content: '峰值温度过高会对元器件造成什么风险？', verdict: null, step: 3, created_at: '2026-12-15T10:00:23Z' },
    { id: 11, role: 'user' as const, kind: 'answer' as const, content: '元器件热损伤、焊点粗糙、甚至烧毁。', verdict: null, step: 3, created_at: '2026-12-15T10:00:30Z' },
    { id: 12, role: 'assistant' as const, kind: 'feedback' as const, content: '全对。三个核心机制都掌握了。', verdict: 'pass' as const, step: 3, created_at: '2026-12-15T10:00:31Z' },
  ],
  today_tokens: 450,
}

// awaiting_answer 恢复态（已有 turns）
const awaitingResumeState = {
  chapter_id: 10,
  status: 'awaiting_answer' as const,
  step: 2,
  total_steps: 3,
  question: '锡膏黏度偏高会导致什么缺陷？',
  turns: [
    { id: 1, role: 'assistant' as const, kind: 'explain' as const, content: '刮刀角度是印刷时刮刀与钢网的夹角，直接影响锡膏下压量。', verdict: null, step: 1, created_at: '2026-12-15T10:00:00Z' },
    { id: 2, role: 'assistant' as const, kind: 'question' as const, content: '刮刀角度调大时，锡膏量会怎样变化？', verdict: null, step: 1, created_at: '2026-12-15T10:00:01Z' },
    { id: 3, role: 'user' as const, kind: 'answer' as const, content: '角度大锡膏少，角度小锡膏多。', verdict: null, step: 1, created_at: '2026-12-15T10:00:10Z' },
    { id: 4, role: 'assistant' as const, kind: 'feedback' as const, content: '对。角度大锡膏下压少，角度小则多。', verdict: 'pass' as const, step: 1, created_at: '2026-12-15T10:00:11Z' },
    { id: 5, role: 'assistant' as const, kind: 'explain' as const, content: '锡膏黏度决定脱模时锡膏能否完整保留在焊盘上。', verdict: null, step: 2, created_at: '2026-12-15T10:00:12Z' },
    { id: 6, role: 'assistant' as const, kind: 'question' as const, content: '锡膏黏度偏高会导致什么缺陷？', verdict: null, step: 2, created_at: '2026-12-15T10:00:13Z' },
  ],
  today_tokens: 280,
}

let root: Root
let host: HTMLDivElement
let qc: QueryClient

async function settle() {
  for (let i = 0; i < 4; i++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 0))
    })
  }
}

function renderCard(_initialState?: LessonTutorState) {
  return act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/lesson/7/10']}>
          <Routes>
            <Route path="/lesson/:goalId/:chapterId" element={<LessonTutorCard chapterId={10} />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
}

function buttonWithText(text: string): HTMLButtonElement {
  const button = [...host.querySelectorAll('button')]
    .find(node => node.textContent?.includes(text))
  if (!button) throw new Error(`button not found: ${text}`)
  return button as HTMLButtonElement
}

function textarea(): HTMLTextAreaElement {
  const ta = host.querySelector('textarea') as HTMLTextAreaElement | null
  if (!ta) throw new Error('textarea not found')
  return ta
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  vi.clearAllMocks()
})

afterEach(async () => {
  await act(async () => root.unmount())
  qc.clear()
  host.remove()
})

describe('LessonTutorCard', () => {
  it('idle：显示入口态，点击「开始理解检查」调用 POST start 并渲染 explain/question', async () => {
    let resolveStart: (value: any) => void
    const startPromise = new Promise(resolve => { resolveStart = resolve })

    mocks.getLessonTutor.mockResolvedValue(idleState)
    mocks.postLessonTutorAction.mockImplementation(async (_chapterId, _body, handlers) => {
      handlers.onStage?.('thinking')
      await startPromise
      handlers.onResult?.(step1State)
    })

    await renderCard()
    await settle()

    // 入口态
    expect(host.textContent).toContain('教练带学')
    expect(host.textContent).toContain('一次只学一个核心机制，答完再进下一个')
    expect(host.textContent).toContain('开始理解检查')
    expect(host.querySelector('textarea')).toBeNull()

    // 点击开始
    await act(async () => buttonWithText('开始理解检查').click())
    await settle()

    // 显示 thinking
    expect(host.textContent).toContain('教练在想…')

    // 完成：渲染 explain + question
    resolveStart!(undefined)
    await settle()

    expect(host.textContent).toContain('刮刀角度是印刷时刮刀与钢网的夹角')
    expect(host.textContent).toContain('刮刀角度调大时，锡膏量会怎样变化？')
    expect(host.textContent).toContain('第 1/3 步')
    expect(host.querySelector('textarea')).not.toBeNull()
  })

  it('awaiting：输入答案点击提交，渲染新 feedback 与下一步问题；空答案不能提交', async () => {
    let resolveAnswer: (value: any) => void
    const answerPromise = new Promise(resolve => { resolveAnswer = resolve })

    mocks.getLessonTutor.mockResolvedValue(step1State)
    mocks.postLessonTutorAction.mockImplementation(async (_chapterId, body, handlers) => {
      if (body.action === 'answer') {
        handlers.onStage?.('thinking')
        await answerPromise
        handlers.onResult?.(step2State)
      }
    })

    await renderCard(step1State)
    await settle()

    // 空答案时提交按钮禁用
    const submitBtn = buttonWithText('提交回答')
    expect(submitBtn.disabled).toBe(true)

    // 输入答案
    const ta = textarea()
    await act(async () => {
      const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set
      setValue?.call(ta, '角度大锡膏少，角度小锡膏多')
      ta.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await settle()

    expect(submitBtn.disabled).toBe(false)

    // 提交
    await act(async () => submitBtn.click())
    await settle()

    // thinking
    expect(host.textContent).toContain('教练在想…')

    // 完成：出现 feedback + 第 2 步问题
    resolveAnswer!(undefined)
    await settle()

    expect(host.textContent).toContain('过了')
    expect(host.textContent).toContain('对。角度大锡膏下压少，角度小则多。')
    expect(host.textContent).toContain('第 2/3 步')
    expect(host.textContent).toContain('锡膏黏度偏高会导致什么缺陷？')
  })

  it('hint：点击后渲染 hint', async () => {
    const hintState = {
      ...step1State,
      turns: [
        ...step1State.turns,
        { id: 3, role: 'assistant' as const, kind: 'hint' as const, content: '提示：角度增大，刮刀更竖，下压力减小。', verdict: null, step: 1, created_at: '2026-12-15T10:00:05Z' },
      ],
    }

    let resolveHint: (value: any) => void
    const hintPromise = new Promise(resolve => { resolveHint = resolve })

    mocks.getLessonTutor.mockResolvedValue(step1State)
    mocks.postLessonTutorAction.mockImplementation(async (_chapterId, body, handlers) => {
      if (body.action === 'hint') {
        handlers.onStage?.('thinking')
        await hintPromise
        handlers.onResult?.(hintState)
      }
    })

    await renderCard(step1State)
    await settle()

    // 点击「给点提示」
    await act(async () => buttonWithText('给点提示').click())
    await settle()

    expect(host.textContent).toContain('教练在想…')

    resolveHint!(undefined)
    await settle()

    expect(host.textContent).toContain('提示：角度增大，刮刀更竖，下压力减小。')
  })

  it('completed：显示通过态，queryByRole(\'textbox\') 为 null', async () => {
    mocks.getLessonTutor.mockResolvedValue(completedState)

    await renderCard(completedState)
    await settle()

    expect(host.textContent).toContain('本章理解检查通过')
    expect(host.textContent).toContain('三个关键点都过了，可以去做本课自测')
    expect(host.querySelector('textarea')).toBeNull()
    expect(host.querySelector('button[type="submit"]')).toBeNull()
  })

  it('error：保留原对话并显示可重试', async () => {
    let resolveError: (value: any) => void
    const errorPromise = new Promise(resolve => { resolveError = resolve })

    mocks.getLessonTutor.mockResolvedValue(step1State)
    mocks.postLessonTutorAction.mockImplementation(async (_chapterId, _body, handlers) => {
      handlers.onStage?.('thinking')
      await errorPromise
      handlers.onError?.('教练暂时没接上，请稍后再试')
    })

    await renderCard(step1State)
    await settle()

    // 先提交触发错误
    const ta = textarea()
    await act(async () => {
      const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set
      setValue?.call(ta, '测试答案')
      ta.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await settle()

    await act(async () => buttonWithText('提交回答').click())
    await settle()

    expect(host.textContent).toContain('教练在想…')

    // 触发错误
    resolveError!(undefined)
    await settle()

    // 保留原对话
    expect(host.textContent).toContain('刮刀角度是印刷时刮刀与钢网的夹角')
    expect(host.textContent).toContain('刮刀角度调大时，锡膏量会怎样变化？')
    // 显示错误 + 重试
    expect(host.textContent).toContain('教练暂时没接上，请稍后再试')
    expect(host.textContent).toContain('重试')
    expect(mocks.postLessonTutorAction).toHaveBeenCalledTimes(1)

    // 点击重试应重发上一次回答
    await act(async () => buttonWithText('重试').click())
    await settle()
    expect(mocks.postLessonTutorAction).toHaveBeenCalledTimes(2)
    expect(mocks.postLessonTutorAction.mock.calls[1][1]).toMatchObject({
      action: 'answer',
      answer: '测试答案',
    })
  })

  it('首次 GET 失败也可重试', async () => {
    mocks.getLessonTutor.mockRejectedValue(new Error('Network error'))

    await renderCard()
    await settle()

    // 显示错误行
    expect(host.textContent).toContain('加载教练状态失败，请重试')
    expect(host.textContent).toContain('重试')

    // 重试后恢复
    mocks.getLessonTutor.mockResolvedValue(step1State)
    await act(async () => buttonWithText('重试').click())
    await settle()

    expect(host.textContent).toContain('刮刀角度是印刷时刮刀与钢网的夹角')
    expect(host.textContent).toContain('第 1/3 步')
  })

  it('awaiting 恢复态：直接显示已有对话和输入框', async () => {
    mocks.getLessonTutor.mockResolvedValue(awaitingResumeState)

    await renderCard(awaitingResumeState)
    await settle()

    expect(host.textContent).toContain('第 2/3 步')
    expect(host.textContent).toContain('对。角度大锡膏下压少，角度小则多。')
    expect(host.textContent).toContain('锡膏黏度偏高会导致什么缺陷？')
    expect(host.querySelector('textarea')).not.toBeNull()
  })
})