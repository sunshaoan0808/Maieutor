import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { InteractiveChallengeDialog } from './InteractiveChallengeDialog'
import * as chalApi from '../../services/interactiveChallengeApi'
import * as memoryApi from '../../services/memoryApi'
import type {
  ChallengeAttempt,
  ChallengeQuestion,
  ChallengeResult,
  ChallengeSummary,
} from '../../services/interactiveChallengeApi'
import { useAuthStore } from '../../stores/authStore'

vi.mock('../../services/interactiveChallengeApi', () => ({
  startInteractiveChallenge: vi.fn(),
  getInteractiveChallenge: vi.fn(),
  answerInteractiveChallenge: vi.fn(),
  saveInteractiveChallengeWrong: vi.fn(),
  saveInteractiveChallengeReflection: vi.fn(),
  startInteractiveDraw: vi.fn(),
  getInteractiveDraw: vi.fn(),
  answerInteractiveDraw: vi.fn(),
  saveInteractiveDrawWrong: vi.fn(),
  saveInteractiveDrawReflection: vi.fn(),
}))

vi.mock('../../services/memoryApi', () => ({
  createMemory: vi.fn(),
}))

vi.mock('../../ui', () => ({
  Dialog: ({ open, title, description, children }: any) => open
    ? <section><h2>{title}</h2>{description && <p>{description}</p>}{children}</section>
    : null,
  Notice: ({ title, children, actions }: any) => <div role="alert"><h3>{title}</h3>{children}{actions}</div>,
  Button: ({ children, loading, variant, block, icon, iconRight, ...props }: any) => (
    <button type="button" {...props}>{children}</button>
  ),
  Input: ({ value, onChange, ...props }: any) => <input value={value ?? ''} onChange={onChange} {...props} />,
}))

const baseQuestions: ChallengeQuestion[] = [
  {
    index: 0, type: 'single_choice', prompt: 'Pick the right one',
    payload: { options: ['Alpha', 'Beta', 'Gamma', 'Delta'] }, state: 'unanswered', attempts: 0,
  },
  {
    index: 1, type: 'fill_blank', prompt: 'Fill it',
    payload: { sentence: '____ is the answer' }, state: 'unanswered', attempts: 0,
  },
  {
    index: 2, type: 'ordering', prompt: 'Order these',
    payload: { items: ['Step B', 'Step A', 'Step C'] }, state: 'unanswered', attempts: 0,
  },
  {
    index: 3, type: 'matching', prompt: 'Match these',
    payload: { left: ['L0', 'L1', 'L2'], right: ['R2', 'R0', 'R1'] }, state: 'unanswered', attempts: 0,
  },
  {
    index: 4, type: 'spot_error', prompt: 'Spot the error',
    payload: { sentences: ['S0', 'S1', 'S2', 'S3'] }, state: 'unanswered', attempts: 0,
  },
]

const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T

const baseAttempt = (): ChallengeAttempt => ({
  id: 12,
  attempt_id: '00000000-0000-4000-8000-000000000012',
  chapter_id: 59,
  chapter_title: 'Chapter 59',
  study_session_id: null,
  status: 'ready',
  error_code: null,
  questions: clone(baseQuestions),
  results: [],
  progress: { answered: 0, total: 5 },
  summary: null,
})

const makeResult = ({ index, ...overrides }: Partial<ChallengeResult> & { index: number }): ChallengeResult => ({
  index,
  attempts: 1,
  completed: false,
  correct: null,
  score: null,
  hint: null,
  user_answer: null,
  reference_answer: null,
  explanation: null,
  source_quote: null,
  concept_id: null,
  wrong_question_id: null,
  confidence: 'certain',
  self_explanation: null,
  ...overrides,
})

const applyFeedback = (attempt: ChallengeAttempt, feedback: ChallengeResult): ChallengeAttempt => {
  const results = attempt.results
    .filter(result => result.index !== feedback.index)
    .concat(feedback)
    .sort((a, b) => a.index - b.index)
  const questions = attempt.questions.map(question => question.index === feedback.index
    ? {
      ...question,
      state: feedback.completed ? 'completed' as const : 'retry' as const,
      attempts: feedback.attempts,
    }
    : question)
  return {
    ...attempt,
    questions,
    results,
    progress: { answered: results.filter(result => result.completed).length, total: 5 },
  }
}

const summary: ChallengeSummary = {
  score: 84,
  correct_count: 4,
  total: 5,
  mastery_before: null,
  mastery_after: null,
  mastery_reason: null,
  mastery: {},
  next_review_at: null,
  wrong_question_ids: { '2': 99 },
}

let root: Root
let host: HTMLDivElement

const flush = async () => {
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 0))
  })
}

const findButton = (label: string) => {
  const button = Array.from(host.querySelectorAll('button')).find(item => (item.textContent || '').includes(label))
  expect(button, `button "${label}"`).toBeTruthy()
  return button as HTMLButtonElement
}

const click = async (label: string) => {
  if (label === '提交') {
    const confidence = Array.from(host.querySelectorAll('button')).find(item => (item.textContent || '').includes('很确定'))
    if (confidence) {
      await act(async () => { confidence.click() })
      await flush()
    }
  }
  const button = findButton(label)
  await act(async () => { button.click() })
  await flush()
}

const type = async (value: string) => {
  const input = host.querySelector('input')!
  expect(input).toBeTruthy()
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setter.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

const renderDialog = async (onOpenChange: (value: boolean) => void = () => {}) => {
  await act(async () => {
    root.render(
      <InteractiveChallengeDialog
        open
        onOpenChange={onOpenChange}
        chapterId={59}
        chapterTitle="Chapter 59"
        studySessionId={null}
      />,
    )
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  localStorage.clear()
  useAuthStore.setState({ user: { id: 7 } as any })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  vi.clearAllMocks()
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  localStorage.clear()
  useAuthStore.setState({ user: null })
  vi.resetAllMocks()
})

it('shows loading, walks the five question types with a hint retry, and reaches the summary', async () => {
  let state = baseAttempt()
  let resolveStart: ((value: ChallengeAttempt) => void) | null = null
  vi.mocked(chalApi.startInteractiveChallenge).mockImplementation(() => new Promise<ChallengeAttempt>(resolve => {
    resolveStart = resolve
  }))
  vi.mocked(chalApi.answerInteractiveChallenge).mockImplementation(async (_id, index, answer) => {
    let feedback: ChallengeResult
    if (index === 0 && state.results.every(result => result.index !== 0)) {
      feedback = makeResult({ index, attempts: 1, hint: 'First hint' })
      state = applyFeedback(state, feedback)
      return { feedback, attempt: state }
    }
    const retry = state.results.find(result => result.index === index)?.attempts === 1
    feedback = makeResult({
      index,
      attempts: retry ? 2 : 1,
      completed: true,
      correct: true,
      score: retry ? 60 : 100,
      user_answer: answer,
      reference_answer: `Reference ${index}`,
      explanation: `Explanation ${index}`,
      source_quote: `Quote ${index}`,
      concept_id: 1,
    })
    state = applyFeedback(state, feedback)
    if (state.progress.answered === 5) {
      state = {
        ...state,
        status: 'completed',
        summary: {
          ...summary,
          score: 92,
          correct_count: 5,
          mastery_before: 50,
          mastery_after: 58,
          wrong_question_ids: {},
        },
      }
    }
    return { feedback, attempt: state }
  })

  await renderDialog()
  expect(host.textContent).toContain('正在准备 5 道互动题…')

  await act(async () => { resolveStart?.(state) })
  await flush()
  expect(host.textContent).toContain('Pick the right one')
  expect(host.textContent).not.toContain('Fill it')
  expect(host.textContent).toContain('约 3 分钟')

  await click('Alpha')
  await click('提交')
  expect(host.textContent).toContain('First hint')
  expect(host.textContent).toContain('回答不正确，还有 1 次机会')
  expect(findButton('跳过看答案')).toBeTruthy()
  expect(host.textContent).not.toContain('回答正确')

  await click('Beta')
  await click('提交')
  expect(host.textContent).toContain('回答正确')
  expect(host.textContent).toContain('Explanation 0')
  expect(host.textContent).toContain('Reference 0')
  expect(host.textContent).toContain('Quote 0')
  await click('下一题')
  expect(host.textContent).toContain('Fill it')

  await type('gradient')
  await click('提交')
  expect(host.textContent).toContain('Explanation 1')
  await click('下一题')
  expect(host.textContent).toContain('Order these')

  await click('Step B')
  expect(findButton('Step B').getAttribute('aria-pressed')).toBe('true')
  await click('重置')
  expect(findButton('Step B').getAttribute('aria-pressed')).toBe('false')
  await click('Step A')
  await click('Step C')
  await click('Step B')
  await click('提交')
  expect(host.textContent).toContain('Explanation 2')
  await click('下一题')
  expect(host.textContent).toContain('Match these')

  await click('L0')
  await click('R0')
  await click('L1')
  await click('R1')
  await click('L2')
  await click('R2')
  await click('提交')
  expect(host.textContent).toContain('Explanation 3')
  await click('下一题')
  expect(host.textContent).toContain('Spot the error')

  await click('S3')
  await click('提交')
  expect(host.textContent).toContain('Explanation 4')
  await click('下一题')

  expect(host.textContent).toContain('挑战完成')
  expect(host.textContent).toContain('答对 5 / 5')
  expect(host.textContent).toContain('92')
  expect(host.textContent).toContain('掌握度 50% → 58%')
  expect(host.textContent).toContain('错题 0 道')

  expect(vi.mocked(chalApi.answerInteractiveChallenge).mock.calls).toEqual([
    [12, 0, '0', false, 'certain'],
    [12, 0, '1', false, 'certain'],
    [12, 1, 'gradient', false, 'certain'],
    [12, 2, JSON.stringify([1, 2, 0]), false, 'certain'],
    [12, 3, JSON.stringify({ '0': 1, '1': 2, '2': 0 }), false, 'certain'],
    [12, 4, '3', false, 'certain'],
  ])
})

it('shows the completion summary and starts a fresh attempt on another round', async () => {
  const completed = baseAttempt()
  const completedQuestions = completed.questions.map(question => ({ ...question, state: 'completed' as const, attempts: 1 }))
  const completedResults = completedQuestions.map(question => makeResult({
    index: question.index,
    completed: true,
    correct: question.index !== 2,
    score: question.index === 2 ? 0 : 100,
    user_answer: 'x',
    reference_answer: `Reference ${question.index}`,
    explanation: `Explanation ${question.index}`,
  }))
  const completedAttempt: ChallengeAttempt = {
    ...completed,
    status: 'completed',
    questions: completedQuestions,
    results: completedResults,
    progress: { answered: 5, total: 5 },
    summary,
  }
  vi.mocked(chalApi.startInteractiveChallenge)
    .mockResolvedValueOnce(completedAttempt)
    .mockResolvedValueOnce(baseAttempt())

  await renderDialog()
  await flush()
  expect(host.textContent).toContain('答对 4 / 5')
  expect(host.textContent).toContain('84')
  expect(host.textContent).toContain('错题 1 道')
  expect(host.textContent).not.toContain('掌握度')

  await click('再来一轮')
  await flush()
  expect(chalApi.startInteractiveChallenge).toHaveBeenCalledTimes(2)
  expect(vi.mocked(chalApi.startInteractiveChallenge).mock.calls[0][0]).toBe(59)
  expect(vi.mocked(chalApi.startInteractiveChallenge).mock.calls[1][0]).toBe(59)
  expect(vi.mocked(chalApi.startInteractiveChallenge).mock.calls[1][1])
    .not.toBe(vi.mocked(chalApi.startInteractiveChallenge).mock.calls[0][1])
  expect(host.textContent).toContain('Pick the right one')
})

it('retries a failed generation with the same attempt UUID', async () => {
  const failed: ChallengeAttempt = {
    ...baseAttempt(),
    status: 'generation_failed',
    error_code: 'generation_unavailable',
    questions: [],
    results: [],
    progress: { answered: 0, total: 5 },
    summary: null,
  }
  vi.mocked(chalApi.startInteractiveChallenge)
    .mockImplementationOnce(async (_chapterId, attemptId) => ({ ...failed, attempt_id: attemptId }))
    .mockResolvedValueOnce(baseAttempt())

  await renderDialog()
  await flush()
  expect(host.textContent).toContain('题目暂时生成失败')
  const firstAttemptId = vi.mocked(chalApi.startInteractiveChallenge).mock.calls[0][1]

  await click('再试一次')
  expect(chalApi.startInteractiveChallenge).toHaveBeenCalledTimes(2)
  expect(vi.mocked(chalApi.startInteractiveChallenge).mock.calls[1][1]).toBe(firstAttemptId)
  expect(host.textContent).toContain('Pick the right one')
})

it('opens an AI discussion with the current question, options, and draft answer', async () => {
  vi.mocked(chalApi.startInteractiveChallenge).mockResolvedValue(baseAttempt())
  const { useCompanion } = await import('../companion/companionStore')
  const originalAskAbout = useCompanion.getState().askAbout
  const askAbout = vi.fn()
  useCompanion.setState({ askAbout, autoPrompt: null, context: null, open: false })
  try {
    const onOpenChange = vi.fn()
    await renderDialog(onOpenChange)
    await flush()
    await click('Alpha')
    await click('和 AI 讨论')

    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(askAbout).toHaveBeenCalledTimes(1)
    const [label, chapterId, options] = askAbout.mock.calls[0]
    expect(label).toBe('挑战第 1 题 · 选择')
    expect(chapterId).toBe(59)
    expect(options.starter).toContain('章节：Chapter 59')
    expect(options.starter).toContain('Pick the right one')
    expect(options.starter).toContain('A. Alpha')
    expect(options.starter).toContain('我目前的想法：A. Alpha')
    expect(options.starter).toContain('先别直接告诉我答案')
  } finally {
    useCompanion.setState({ askAbout: originalAskAbout })
  }
})

it('marks a question as unknown for zero points and saves it to long-term memory', async () => {
  vi.mocked(chalApi.startInteractiveChallenge).mockResolvedValue(baseAttempt())
  vi.mocked(chalApi.answerInteractiveChallenge).mockImplementation(async (_id, index) => {
    const feedback = makeResult({
      index,
      completed: true,
      correct: false,
      score: 0,
      user_answer: '不会',
      reference_answer: 'Beta',
      explanation: 'Alpha is a distractor.',
      wrong_question_id: 501,
      self_reported_unknown: true,
    })
    return { feedback, attempt: applyFeedback(baseAttempt(), feedback) }
  })
  vi.mocked(memoryApi.createMemory).mockResolvedValue({ id: 9 } as any)

  await renderDialog()
  await flush()
  await click('不会')

  expect(chalApi.answerInteractiveChallenge).toHaveBeenCalledWith(12, 0, '', true, null)
  expect(host.textContent).toContain('回答错误')
  expect(host.textContent).toContain('Beta')
  expect(host.textContent).toContain('已存错题')

  await click('长期记忆')
  expect(memoryApi.createMemory).toHaveBeenCalledTimes(1)
  const payload = vi.mocked(memoryApi.createMemory).mock.calls[0][0]
  expect(payload.category).toBe('practice')
  expect(payload.memory_key).toContain('Pick the right one')
  expect(payload.memory_value).toContain('Beta')
  expect(payload.memory_value).toContain('Alpha is a distractor.')
  expect(host.textContent).toContain('已存长期记忆')
})

it('manually saves the current question as a wrong question and prevents duplicates', async () => {
  vi.mocked(chalApi.startInteractiveChallenge).mockResolvedValue(baseAttempt())
  vi.mocked(chalApi.saveInteractiveChallengeWrong).mockResolvedValue({
    saved: true,
    already_saved: false,
    wrong_question_id: 601,
    question_id: 701,
  })

  await renderDialog()
  await flush()
  await click('存为错题')

  expect(chalApi.saveInteractiveChallengeWrong).toHaveBeenCalledWith(12, 0)
  expect(host.textContent).toContain('已存错题')
  const button = findButton('已存错题')
  expect(button.disabled).toBe(true)
  expect(chalApi.saveInteractiveChallengeWrong).toHaveBeenCalledTimes(1)
})

it('resumes a stored attempt at the first unfinished question and shows its retry hint', async () => {
  const result0 = makeResult({
    index: 0,
    completed: true,
    correct: true,
    score: 100,
    user_answer: '1',
    reference_answer: 'Beta',
    explanation: 'Explanation 0',
  })
  const result1 = makeResult({ index: 1, attempts: 1, hint: 'Retry hint' })
  const resumed = applyFeedback(baseAttempt(), result0)
  const withRetry = applyFeedback(resumed, result1)
  localStorage.setItem(
    'mnemox.interactive-challenge:user:7:chapter:59',
    JSON.stringify({ attemptId: resumed.attempt_id, challengeId: resumed.id }),
  )
  vi.mocked(chalApi.getInteractiveChallenge).mockResolvedValue(withRetry)

  await renderDialog()
  await flush()
  expect(chalApi.getInteractiveChallenge).toHaveBeenCalledWith(12)
  expect(chalApi.startInteractiveChallenge).not.toHaveBeenCalled()
  expect(host.textContent).toContain('Fill it')
  expect(host.textContent).toContain('Retry hint')
  expect(host.textContent).toContain('回答不正确，还有 1 次机会')
  expect(findButton('跳过看答案')).toBeTruthy()
  expect(host.textContent).not.toContain('Pick the right one')
})


it('requires pre-answer confidence, records it, and saves a post-correct reflection', async () => {
  vi.mocked(chalApi.startInteractiveChallenge).mockResolvedValue(baseAttempt())
  vi.mocked(chalApi.answerInteractiveChallenge).mockImplementation(async (_id, index, answer) => {
    const feedback = makeResult({
      index,
      completed: true,
      correct: true,
      score: 100,
      user_answer: answer,
      reference_answer: 'Beta',
      explanation: 'Explanation',
      confidence: 'certain',
      self_explanation: null,
    })
    return { feedback, attempt: applyFeedback(baseAttempt(), feedback) }
  })
  vi.mocked(chalApi.saveInteractiveChallengeReflection).mockResolvedValue({
    saved: true,
    self_explanation: '因为能量守恒',
  })

  await renderDialog()
  await flush()
  await click('Alpha')
  expect(findButton('提交').disabled).toBe(true)
  await click('很确定')
  expect(findButton('提交').disabled).toBe(false)
  await click('提交')

  expect(chalApi.answerInteractiveChallenge).toHaveBeenCalledWith(12, 0, '0', false, 'certain')
  expect(host.textContent).toContain('答前把握度：很确定')
  expect(host.textContent).toContain('再想一步')
  const textarea = host.querySelector('textarea')!
  expect(textarea).toBeTruthy()
  expect(findButton('记下理由').disabled).toBe(true)
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setter.call(textarea, '因为能量守恒')
    textarea.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await flush()
  await click('记下理由')
  expect(chalApi.saveInteractiveChallengeReflection).toHaveBeenCalledWith(
    12, 0, '因为能量守恒',
  )
  expect(host.textContent).toContain('已记下：因为能量守恒')
})

it('walks a draw-mode card round with flip-to-reveal, self-rating, memory save, and summary', async () => {
  const cardQuestions: ChallengeQuestion[] = Array.from({ length: 5 }, (_, index) => ({
    index,
    type: 'card' as const,
    prompt: `Card prompt ${index}`,
    payload: {
      back: `Card answer ${index}`,
      explanation: `Card explanation ${index}`,
      source_quote: `Card quote ${index}`,
    },
    state: 'unanswered' as const,
    attempts: 0,
  }))
  const drawAttempt: ChallengeAttempt = {
    ...baseAttempt(),
    id: 21,
    questions: cardQuestions,
    draw_mode: 'cards',
  }
  let drawState = drawAttempt
  vi.mocked(chalApi.startInteractiveDraw).mockResolvedValue(drawAttempt)
  vi.mocked(chalApi.answerInteractiveDraw).mockImplementation(async (_id, payload) => {
    const known = payload.known === true
    const feedback = makeResult({
      index: payload.index,
      completed: true,
      correct: known,
      score: known ? 100 : 0,
      user_answer: known ? 'known' : 'again',
      reference_answer: `Card answer ${payload.index}`,
      explanation: `Card explanation ${payload.index}`,
      source_quote: `Card quote ${payload.index}`,
    })
    drawState = applyFeedback(drawState, feedback)
    if (drawState.progress.answered === 5) {
      drawState = {
        ...drawState,
        status: 'completed',
        summary: {
          ...summary,
          score: 80,
          correct_count: 4,
          draw_mode: 'cards',
          cards_total: 5,
          cards_known: 4,
          questions_total: 0,
          questions_correct: 0,
          wrong_question_ids: {},
        },
      }
    }
    return { feedback, attempt: drawState }
  })
  vi.mocked(memoryApi.createMemory).mockResolvedValue({ id: 10 } as any)

  await act(async () => {
    root.render(
      <InteractiveChallengeDialog
        open
        onOpenChange={() => {}}
        chapterId={59}
        chapterTitle="Chapter 59"
        studySessionId={null}
        mode="cards"
      />,
    )
  })
  await flush()

  expect(chalApi.startInteractiveDraw).toHaveBeenCalledWith(59, expect.any(String), 'cards', null)
  expect(host.textContent).toContain('抽卡模式')
  expect(host.textContent).toContain('5 张知识卡')
  expect(host.textContent).toContain('Card prompt 0')
  expect(host.textContent).not.toContain('Card answer 0')
  expect(host.textContent).toContain('先自己回忆，再翻面核对')

  await click('翻面看答案')
  expect(host.textContent).toContain('Card answer 0')
  expect(host.textContent).toContain('Card explanation 0')
  expect(host.textContent).toContain('Card quote 0')
  expect(host.textContent).not.toContain('存为错题')
  await click('记住了')
  expect(chalApi.answerInteractiveDraw).toHaveBeenCalledWith(21, { index: 0, known: true })
  expect(host.textContent).toContain('长期记忆')
  expect(host.textContent).not.toContain('存为错题')

  await click('长期记忆')
  expect(memoryApi.createMemory).toHaveBeenCalledTimes(1)
  expect(vi.mocked(memoryApi.createMemory).mock.calls[0][0].memory_key).toContain('抽卡核心知识')
  await click('下一张')

  for (let index = 1; index < 5; index++) {
    expect(host.textContent).toContain(`Card prompt ${index}`)
    await click('翻面看答案')
    await click(index === 4 ? '还没记住' : '记住了')
    expect(host.textContent).toContain(index === 4 ? '再复习一下' : 'Card explanation')
    await click('下一张')
  }

  expect(host.textContent).toContain('抽卡完成')
  expect(host.textContent).toContain('记住 4 / 5')
  expect(host.textContent).toContain('再抽 5 张')
  expect(chalApi.answerInteractiveDraw).toHaveBeenCalledTimes(5)
})

it('shows the first draw card immediately and adopts background cards without losing the reader', async () => {
  const card = (index: number): ChallengeQuestion => ({
    index,
    type: 'card',
    prompt: `Progressive prompt ${index}`,
    payload: {
      back: `Progressive answer ${index}`,
      explanation: `Progressive explanation ${index}`,
      source_quote: `Progressive quote ${index}`,
    },
    state: 'unanswered',
    attempts: 0,
  })
  const first: ChallengeAttempt = {
    ...baseAttempt(),
    id: 33,
    draw_mode: 'cards',
    questions: [card(0)],
    progress: { answered: 0, total: 5 },
    generation: { total: 15, generated: 1, pending: true, failed: false },
  }
  const updated: ChallengeAttempt = {
    ...first,
    questions: [card(0), card(1)],
    generation: { total: 15, generated: 2, pending: false, failed: false },
  }
  vi.mocked(chalApi.startInteractiveDraw).mockResolvedValue(first)
  vi.mocked(chalApi.getInteractiveDraw).mockResolvedValue(updated)
  vi.mocked(chalApi.answerInteractiveDraw).mockImplementation(async (_id, payload) => {
    const feedback = makeResult({
      index: payload.index,
      completed: true,
      correct: payload.known === true,
      score: payload.known === true ? 100 : 0,
      user_answer: payload.known === true ? 'known' : 'again',
      reference_answer: `Progressive answer ${payload.index}`,
      explanation: `Progressive explanation ${payload.index}`,
    })
    return {
      feedback,
      attempt: {
        ...first,
        questions: first.questions.map(question => question.index === 0
          ? { ...question, state: 'completed' as const, attempts: 1 }
          : question),
        results: [feedback],
        progress: { answered: 1, total: 5 },
      },
    }
  })

  await act(async () => {
    root.render(
      <InteractiveChallengeDialog
        open
        onOpenChange={() => {}}
        chapterId={59}
        chapterTitle="Chapter 59"
        studySessionId={null}
        mode="cards"
      />,
    )
  })
  await flush()

  expect(host.textContent).toContain('Progressive prompt 0')
  expect(host.textContent).toContain('已备好 1/15 张')
  await click('翻面看答案')
  await click('记住了')
  await click('下一张')
  expect(host.textContent).toContain('下一张卡正在后台生成')
  expect(host.textContent).not.toContain('抽卡完成')

  await act(async () => { await new Promise(resolve => setTimeout(resolve, 2100)) })
  await flush()
  await click('下一张')
  expect(host.textContent).toContain('Progressive prompt 1')
})
