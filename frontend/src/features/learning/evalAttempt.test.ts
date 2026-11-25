import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { setApiSessionUser } from '../../services/sessionScope'
import { submitEvaluationAttempt } from './evalAttempt'

const input = { task_id: 3, output_text: 'My explanation', rubric: 'Accuracy', task_version: 1 }
const saved = (user = 7) => JSON.parse(localStorage.getItem(`mnemox.eval-attempt:${user}:3`) ?? 'null')
beforeEach(() => { localStorage.clear(); setApiSessionUser(7) })
afterEach(() => { vi.unstubAllGlobals(); setApiSessionUser(null) })

it('reuses the exact payload after a response is lost even when task version was pulled', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('response lost'))
    .mockResolvedValue(new Response(JSON.stringify({ score: 85 }), { headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetch)
  await expect(submitEvaluationAttempt(input)).rejects.toThrow()
  const id = saved().id
  await submitEvaluationAttempt({ ...input, task_version: 2 })
  const posted = JSON.parse(fetch.mock.calls[1][1].body)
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
  fetch.mockImplementation(async () => new Response(JSON.stringify({ score: 72 }), { headers: { 'Content-Type': 'application/json' } }))
  await submitEvaluationAttempt({ ...input, output_text: 'Revised explanation' })
  expect(saved().id).toBe(second)
  await submitEvaluationAttempt({ ...input, output_text: 'Revised explanation' })
  expect(saved().id).not.toBe(second)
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
