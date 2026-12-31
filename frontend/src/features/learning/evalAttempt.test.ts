import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { setApiSessionUser } from '../../services/sessionScope'
import { requestOutputFeedback } from '../../services/learningApi'
import { submitEvaluationAttempt, submitPilotEvaluationAttempt } from './evalAttempt'

const input = { task_id: 3, output_text: 'My explanation', rubric: 'Accuracy', task_version: 1 }
const saved = (user = 7) => JSON.parse(localStorage.getItem(`mnemox.eval-attempt:${user}:3`) ?? 'null')
const boundary = [
  { boundary_type: 'applicability', question: '适用边界？', answer: '只有符合原文条件才适用', source_hint: '原文一' },
  { boundary_type: 'failure', question: '何时失效？', answer: '超过温度上限时失效', source_hint: '原文二' },
  { boundary_type: 'transfer', question: '能否迁移？', answer: '不能直接迁移到其他材料', source_hint: '原文三' },
]
const pilotInput = { ...input, boundary_answers: boundary }
const pilotReceipt = () => new Response(JSON.stringify({
  score: 88, passed: true, task_id: 3, evaluation_id: 8, attempt_id: saved().id,
  output_text: saved().body.output_text, task: {id: 3, sync_version: 2, status: 'completed'},
}), {headers: {'Content-Type': 'application/json'}})
it('pilot evaluation reuses the exact payload and boundary answers after a lost response', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('response lost'))
    .mockImplementation(pilotReceipt)
  vi.stubGlobal('fetch', fetch)
  await expect(submitPilotEvaluationAttempt(pilotInput)).rejects.toThrow()
  const id = saved().id
  await submitPilotEvaluationAttempt({ ...pilotInput, task_version: 2 })
  const posted = JSON.parse(fetch.mock.calls[1][1].body)
  expect(fetch.mock.calls[1][0]).toBe('/api/learning/evaluate-output')
  expect(posted.attempt_id).toBe(id)
  expect(posted.task_version).toBe(1)
  expect(posted.boundary_answers).toEqual(boundary)
  expect(saved().done).toBe(true)
})
it('changed boundary answers get a fresh pilot evaluation ID and stale rejection releases the attempt', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('offline'))
    .mockResolvedValueOnce(new Response(JSON.stringify({detail: 'stale'}), {status: 409}))
    .mockImplementation(pilotReceipt)
  vi.stubGlobal('fetch', fetch)
  await expect(submitPilotEvaluationAttempt(pilotInput)).rejects.toThrow()
  const first = saved().id
  const changed = [...boundary.slice(0, 2), {...boundary[2], answer: '结合工况迁移有前提'}]
  await expect(submitPilotEvaluationAttempt({ ...pilotInput, boundary_answers: changed })).rejects.toThrow()
  const second = saved().id
  expect(second).not.toBe(first)
  expect(saved().done).toBe(true)
  await submitPilotEvaluationAttempt({ ...pilotInput, boundary_answers: changed, task_version: 4 })
  const third = saved().id
  expect(third).not.toBe(second)
  expect(JSON.parse(fetch.mock.calls[2][1].body).task_version).toBe(4)
})

const receipt = () => new Response(JSON.stringify({score:null, task_id:3, evaluation_id:8, attempt_id:saved().id,
  output_text:saved().body.output_text, task:{id:3, sync_version:2, status:'completed'}}), {headers:{'Content-Type':'application/json'}})
beforeEach(() => { localStorage.clear(); setApiSessionUser(7) })
afterEach(() => { vi.unstubAllGlobals(); setApiSessionUser(null) })

it('reuses the exact payload after a response is lost even when task version was pulled', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('response lost'))
    .mockImplementation(receipt)
  vi.stubGlobal('fetch', fetch)
  await expect(submitEvaluationAttempt(input)).rejects.toThrow()
  const id = saved().id
  await submitEvaluationAttempt({ ...input, task_version: 2 })
  const posted = JSON.parse(fetch.mock.calls[1][1].body)
  expect(fetch.mock.calls[1][0]).toBe('/api/learning/output-submissions')
  expect(posted.attempt_id).toBe(id)
  expect(posted.task_version).toBe(1)
  expect(saved().done).toBe(true)
})

it('revised answers and completed attempts get fresh IDs', async () => {
  const fetch = vi.fn().mockRejectedValue(new TypeError('offline'))
  vi.stubGlobal('fetch', fetch)
  await expect(submitEvaluationAttempt(input)).rejects.toThrow()
  const first = saved().id
  await expect(submitEvaluationAttempt({ ...input, output_text: 'Revised explanation' })).rejects.toThrow()
  const second = saved().id
  expect(second).not.toBe(first)
  fetch.mockImplementation(receipt)
  await submitEvaluationAttempt({ ...input, output_text: 'Revised explanation' })
  expect(saved().id).toBe(second)
  await submitEvaluationAttempt({ ...input, output_text: 'Revised explanation' })
  expect(saved().id).not.toBe(second)
})

it('will not accept a stray 200 or discard an uncertain attempt, but releases a stale version after rejection', async()=>{
  const fetch = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({score:98})))
    .mockResolvedValueOnce(new Response(JSON.stringify({detail:'stale'}),{status:409})).mockImplementation(receipt)
  vi.stubGlobal('fetch',fetch)
  await expect(submitEvaluationAttempt(input)).rejects.toThrow()
  const id = saved().id
  expect(saved().done).toBe(false)
  await expect(submitEvaluationAttempt(input)).rejects.toThrow()
  await submitEvaluationAttempt({...input,task_version:4})
  expect(saved().id).not.toBe(id)
  expect(saved().body.task_version).toBe(4)
})

it('keeps attempts separate across accounts and ignores malformed cache', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')))
  localStorage.setItem('mnemox.eval-attempt:7:3', '{broken')
  await expect(submitEvaluationAttempt(input)).rejects.toThrow()
  const id = saved().id
  setApiSessionUser(8)
  await expect(submitEvaluationAttempt(input)).rejects.toThrow()
  expect(saved(8).id).not.toBe(id)
  expect(saved(7).id).toBe(id)
})

it('retries feedback by saved ID without sending the original answer or session again',async()=>{
  const fetch=vi.fn().mockImplementationOnce(receipt)
    .mockResolvedValueOnce(new Response('',{status:503}))
    .mockResolvedValueOnce(new Response(JSON.stringify({score:79})))
  vi.stubGlobal('fetch',fetch)
  const submission=await submitEvaluationAttempt({...input,study_session_id:22,expected_policy:'submit'})
  await expect(requestOutputFeedback(submission.attempt_id!)).rejects.toThrow()
  expect((await requestOutputFeedback(submission.attempt_id!)).score).toBe(79)
  for (const [url,options] of fetch.mock.calls.slice(1)) {
    expect(url).toBe(`/api/learning/output-submissions/${submission.attempt_id}/feedback`)
    expect(options.method).toBe('POST')
    expect(options.body).toBeUndefined()
  }
})
