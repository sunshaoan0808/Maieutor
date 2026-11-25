import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { Simulate } from 'react-dom/test-utils'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ChapterQuizDialog } from './ChapterQuizDialog'
import * as api from '../../services/chapterQuizApi'
import { useAuthStore } from '../../stores/authStore'
import { useLocaleStore } from '../../i18n'

vi.mock('../../services/chapterQuizApi', () => ({
  getLatestChapterQuiz: vi.fn(), startChapterQuiz: vi.fn(), getChapterQuiz: vi.fn(), saveChapterQuizAnswers: vi.fn(),
  submitChapterQuiz: vi.fn(), addChapterQuizMistakes: vi.fn(),
}))
vi.mock('../../ui', () => ({
  Dialog: ({open, title, children}: any) => open ? <section><h2>{title}</h2>{children}</section> : null,
  Notice: ({title, children, actions}: any) => <div><h3>{title}</h3>{children}{actions}</div>,
  Button: ({children, loading, variant, ...props}: any) => <button {...props}>{children}</button>,
  Textarea: ({autoGrow, maxHeight, ...props}: any) => <textarea {...props} />,
}))
const ready: api.ChapterQuiz = {
  id: 15, attempt_id: '00000000-0000-4000-8000-000000000015', chapter_id: 3, study_session_id: null,
  chapter_title: 'Energy', status: 'ready', questions: [0,1,2].map(index => ({index, question: 'Question ' + index})),
  answers: {}, score: null, error_code: null, wrong_question_ids: {}, next_review_at: null, result: null,
}
const completed: api.ChapterQuiz = {
  ...ready, status: 'completed', score: 50, answers: {'0':'A', '1':'B', '2':'C'},
  result: {score:50, feedback:'Revisit energy.', mastery_before:null, mastery_after:null, mastery_reason:'evidence_insufficient',
    mastery:{coverage:1, confidence:.5, observed_concepts:1, total_concepts:1, model_version:'test'},
    next_steps:[], items: [0,1,2].map(index => ({index, question:'Question ' + index, user_answer:['A','B','C'][index],
      reference_answer:'Reference ' + index, explanation:'Explanation ' + index, verdict: ['correct','partial','wrong'][index] as any, score:[100,50,0][index], concept_id:1}))}
}
let root: Root, host: HTMLDivElement, client: QueryClient
beforeEach(() => {
  Object.assign(globalThis, {IS_REACT_ACT_ENVIRONMENT: true})
  localStorage.clear()
  useAuthStore.setState({user: {id: 7} as any})
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
  client = new QueryClient({defaultOptions:{queries:{retry:false}}})
  vi.mocked(api.getLatestChapterQuiz).mockResolvedValue(null)
  vi.mocked(api.startChapterQuiz).mockResolvedValue(ready)
  vi.mocked(api.submitChapterQuiz).mockResolvedValue(completed)
  vi.mocked(api.saveChapterQuizAnswers).mockImplementation(async (_id, answers) => ({...ready, answers}))
})
afterEach(() => {
  act(() => root.unmount()); host.remove(); client.clear(); vi.resetAllMocks()
  useAuthStore.setState({user:null}); useLocaleStore.getState().setLocale('zh-CN')
})
async function render() {
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter><ChapterQuizDialog open onOpenChange={() => {}} chapterId={3}/></MemoryRouter></QueryClientProvider>))
}
async function click(label: string) {
  const button = Array.from(host.querySelectorAll('button')).find(b => b.textContent === label)!
  expect(button).toBeTruthy()
  await act(async () => button.click())
}
async function answer(value: string) {
  const input = host.querySelector('textarea')!
  await act(async () => { input.value = value; Simulate.change(input) })
}

it('answers one question at a time, saves drafts, shows all item feedback and adds mistakes only on click', async () => {
  const invalidation = vi.spyOn(client, 'invalidateQueries')
  await render()
  expect(host.textContent).toContain('Question 0')
  expect(host.textContent).not.toContain('Question 1')
  await answer('A'); await click('保存并继续')
  await answer('B'); await click('保存并继续')
  await answer('C'); await click('提交答案')
  expect(api.submitChapterQuiz).toHaveBeenCalledWith(15, {'0':'A','1':'B','2':'C'})
  expect(invalidation).toHaveBeenCalledWith({queryKey:['day-progress']})
  expect(host.textContent).toContain('部分正确')
  expect(host.textContent).toContain('Reference 2')
  expect(host.textContent).toContain('本章掌握情况待更多练习验证')
  for (const part of ['result', 'change', 'next']) expect(host.querySelector('[data-feedback="' + part + '"]')).toBeTruthy()
  expect(api.addChapterQuizMistakes).not.toHaveBeenCalled()
  vi.mocked(api.addChapterQuizMistakes).mockResolvedValue({...completed, wrong_question_ids:{'1':20,'2':21}})
  await click('把错题加入错题本')
  expect(api.addChapterQuizMistakes).toHaveBeenCalledWith(15, [1,2])
  expect(host.textContent).toContain('已加入错题本')
})

it('restores a persisted result in English without creating or submitting another attempt', async () => {
  useLocaleStore.getState().setLocale('en-US')
  localStorage.setItem('mnemox.chapter-quiz:user:7:chapter:3:session:none', JSON.stringify({requestId:ready.attempt_id,id:15}))
  vi.mocked(api.getChapterQuiz).mockResolvedValue(completed)
  await render()
  expect(api.getChapterQuiz).toHaveBeenCalledWith(15)
  expect(api.startChapterQuiz).not.toHaveBeenCalled()
  expect(host.textContent).toContain('Partly correct')
  expect(host.textContent).toContain('Your answer')
  expect(host.textContent).toContain('More practice will help verify chapter mastery')
  expect(host.textContent).not.toContain('正确')
})

it('preserves submitted answers after grading failure and retries the same attempt', async () => {
  localStorage.setItem('mnemox.chapter-quiz:user:7:chapter:3:session:none', JSON.stringify({requestId:ready.attempt_id,id:15}))
  vi.mocked(api.getChapterQuiz).mockResolvedValue({...ready,status:'grading_failed',answers:completed.answers})
  await render()
  expect(host.textContent).toContain('答案已保存')
  expect(host.querySelector('textarea')).toBeNull()
  await click('重试本次练习')
  expect(api.submitChapterQuiz).toHaveBeenCalledWith(15, completed.answers)
})

it('does not restore another account quiz or draft', async () => {
  localStorage.setItem('mnemox.chapter-quiz:user:99:chapter:3:session:none', JSON.stringify({requestId:ready.attempt_id,id:15,draft:{'0':'private'}}))
  await render()
  expect(api.getChapterQuiz).not.toHaveBeenCalled()
  expect(host.textContent).not.toContain('private')
  expect(host.querySelector('textarea')?.value).toBe('')
})


it('recovers the latest server result on a new device with no local attempt cache', async () => {
  vi.mocked(api.getLatestChapterQuiz).mockResolvedValue(completed)
  await render()
  expect(host.textContent).toContain('章节小测结果')
  expect(api.startChapterQuiz).not.toHaveBeenCalled()
  expect(api.submitChapterQuiz).not.toHaveBeenCalled()
})
