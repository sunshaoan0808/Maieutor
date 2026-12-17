import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ChallengeEntryCard } from './ChallengeEntryCard'
import * as chalApi from '../../services/interactiveChallengeApi'
import type { ChallengeAttempt, ChallengeQuestion } from '../../services/interactiveChallengeApi'
import { useAuthStore } from '../../stores/authStore'

vi.mock('../../services/interactiveChallengeApi', () => ({
  startInteractiveChallenge: vi.fn(),
  getInteractiveChallenge: vi.fn(),
  answerInteractiveChallenge: vi.fn(),
  saveInteractiveChallengeWrong: vi.fn(),
  startInteractiveDraw: vi.fn(),
  getInteractiveDraw: vi.fn(),
  answerInteractiveDraw: vi.fn(),
  saveInteractiveDrawWrong: vi.fn(),
}))

vi.mock('../../ui', () => ({
  Button: ({ children, loading, variant, block, icon, iconRight, ...props }: any) => (
    <button type="button" {...props}>{children}</button>
  ),
  Dialog: ({ open, title, description, children }: any) => open
    ? <section data-dialog><h2>{title}</h2>{description && <p>{description}</p>}{children}</section>
    : null,
  Notice: ({ title, children, actions }: any) => <div><h3>{title}</h3>{children}{actions}</div>,
  Input: ({ value, onChange, ...props }: any) => <input value={value ?? ''} onChange={onChange} {...props} />,
}))

const questions: ChallengeQuestion[] = [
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

const readyAttempt: ChallengeAttempt = {
  id: 12,
  attempt_id: '00000000-0000-4000-8000-000000000012',
  chapter_id: 59,
  chapter_title: 'Chapter 59',
  study_session_id: 77,
  status: 'ready',
  error_code: null,
  questions,
  results: [],
  progress: { answered: 0, total: 5 },
  summary: null,
}

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  localStorage.clear()
  useAuthStore.setState({ user: { id: 7 } as any })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  vi.clearAllMocks()
  vi.mocked(chalApi.startInteractiveChallenge).mockResolvedValue(readyAttempt)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  localStorage.clear()
  useAuthStore.setState({ user: null })
  vi.resetAllMocks()
})

it('returns null when chapterId is missing', async () => {
  await act(async () => {
    root.render(<ChallengeEntryCard chapterId={null} />)
  })
  expect(host.innerHTML).toBe('')
})

it('renders the card and opens the lazily loaded dialog with forwarded props', async () => {
  await act(async () => {
    root.render(
      <ChallengeEntryCard chapterId={59} chapterTitle="Chapter 59" studySessionId={77} variant="lesson" />,
    )
  })
  expect(host.textContent).toContain('3 分钟挑战')
  expect(host.textContent).toContain('读完不如做会')
  expect(host.textContent).toContain('5 道互动题 · 选择 / 填空 / 排序 / 配对 / 挑错，约 3 分钟')
  expect(host.querySelector('section')?.getAttribute('data-variant')).toBe('lesson')
  expect(chalApi.startInteractiveChallenge).not.toHaveBeenCalled()

  const button = Array.from(host.querySelectorAll('button')).find(item => item.textContent?.includes('开始挑战'))!
  expect(button).toBeTruthy()
  await act(async () => {
    button.click()
    await Promise.resolve()
    await Promise.resolve()
  })
  for (let attempt = 0; attempt < 40 && vi.mocked(chalApi.startInteractiveChallenge).mock.calls.length === 0; attempt++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 25))
    })
  }

  expect(chalApi.startInteractiveChallenge).toHaveBeenCalledWith(59, expect.any(String), 77)
  expect(host.querySelector('[data-dialog]')).toBeTruthy()
  expect(host.textContent).toContain('Chapter 59')
  expect(host.textContent).toContain('Pick the right one')
})


it('starts a five-card knowledge draw from the draw panel', async () => {
  vi.mocked(chalApi.startInteractiveDraw).mockResolvedValue({
    ...readyAttempt,
    id: 21,
    questions: [],
    draw_mode: 'cards',
  })
  await act(async () => {
    root.render(
      <ChallengeEntryCard chapterId={59} chapterTitle="Chapter 59" studySessionId={77} variant="lesson" />,
    )
  })

  const cardsTab = Array.from(host.querySelectorAll('button')).find(item => item.textContent?.trim() === '知识卡')!
  await act(async () => { cardsTab.click() })
  const drawButton = Array.from(host.querySelectorAll('button')).find(item => item.textContent?.includes('抽 5 张'))!
  expect(drawButton).toBeTruthy()
  await act(async () => { drawButton.click() })

  for (let attempt = 0; attempt < 40 && vi.mocked(chalApi.startInteractiveDraw).mock.calls.length === 0; attempt++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 25))
    })
  }
  expect(chalApi.startInteractiveDraw).toHaveBeenCalledWith(59, expect.any(String), 'cards', 77)
  expect(host.querySelector('[data-dialog]')).toBeTruthy()
})
