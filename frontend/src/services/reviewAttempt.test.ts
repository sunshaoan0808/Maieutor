/// <reference types="vitest/jsdom" />
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setApiSessionUser } from './sessionScope'
import { beginReviewAttempt, pendingReviewAttempt, submitReviewAttempt } from './reviewAttempt'
import { beginReviewTask, completeReviewTask, getReviewContent, submitReviewAnswers, type ReviewContent } from './reviewApi'
import { reviewWrongQuestion } from './wrongQuestionApi'

beforeEach(() => {
  // Node 26 can shadow jsdom's storage with an unavailable process-global store.
  vi.stubGlobal('localStorage', jsdom.window.localStorage)
  localStorage.clear()
  setApiSessionUser(7)
})
afterEach(() => { vi.unstubAllGlobals(); setApiSessionUser(null) })

it('retains the attempt across lost responses and blocks changed scores until reconciled', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('response lost'))
    .mockResolvedValue(new Response(JSON.stringify({ score: 85 }), { headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetch)
  const path = '/api/review/tasks/1/complete'
  await expect(submitReviewAttempt(path, { quality: 5, coach_action_attempt_id: 'coach-original' })).rejects.toThrow()
  const id = pendingReviewAttempt(path)!.id
  beginReviewAttempt(path)
  expect(pendingReviewAttempt(path)!.id).toBe(id)
  await expect(submitReviewAttempt(path, { quality: 1 })).rejects.toThrow('相同评分')
  await submitReviewAttempt(path, { quality: 5 })
  expect(JSON.parse(fetch.mock.calls[1][1].body).attempt_id).toBe(id)
  expect(JSON.parse(fetch.mock.calls[1][1].body).coach_action_attempt_id).toBe('coach-original')
  expect(pendingReviewAttempt(path)!.done).toBe(true)
  beginReviewAttempt(path)
  expect(pendingReviewAttempt(path)).toBeNull()
})

it('never restores another account attempt', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')))
  await expect(submitReviewAttempt('/review', { quality: 5 })).rejects.toThrow()
  setApiSessionUser(8)
  expect(pendingReviewAttempt('/review')).toBeNull()
})

it('replays chapter question IDs, original options, full answer and token without posting display data', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('offline')).mockResolvedValue(Response.json({ schedule_updated: false }))
  vi.stubGlobal('fetch', fetch)
  const content: ReviewContent = { summary: [], review_token: 'bound', source: 'free_ai',
    questions: [{ id: 83, type: 'choice', question: 'Which?', options: ['选项一', '选项二'] }] }
  const data = { review_token: 'bound', answers: [{ question_id: 83, answer: '选项二' }], coach_action_attempt_id: 'original' }
  await expect(submitReviewAnswers(3, data, content)).rejects.toThrow()
  beginReviewTask(3)
  const restored = await getReviewContent(3)
  expect(restored.questions).toEqual(content.questions)
  expect(restored.pending_answers).toEqual({ 83: '选项二' })
  await submitReviewAnswers(3, { ...data, coach_action_attempt_id: null }, restored)
  const posted = JSON.parse(fetch.mock.calls[0][1].body)
  expect(posted).toEqual({ ...data, attempt_id: expect.any(String) })
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual(posted)
})

it('a rejected version does not keep reopening the stale attempt', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(Response.json({ detail: '题目变更' }, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ review_token: 'new', summary: [], questions: [] })))
  await expect(submitReviewAnswers(2, { review_token: 'old', answers: [{ question_id: 1, answer: 'X' }] },
    { summary: [], questions: [] })).rejects.toThrow()
  expect((await getReviewContent(2)).review_token).toBe('new')
})

it('restores just the unconfirmed self-rating instead of issuing new chapter questions', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('response lost')).mockResolvedValueOnce(Response.json({}))
  vi.stubGlobal('fetch', fetch)
  await expect(completeReviewTask(4, 3, 'coach', undefined,
    { chapter_rating: true, expected_due_at: '2026-12-01T00:00:00Z' })).rejects.toThrow()
  beginReviewTask(4)
  expect((await getReviewContent(4)).pending_rating).toBe(3)
  await completeReviewTask(4, 3, null, undefined, { chapter_rating: true, expected_due_at: '2026-12-03T00:00:00Z' })
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual(JSON.parse(fetch.mock.calls[0][1].body))
})

it('retries the displayed opportunity after the queue has moved forward', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('response lost')).mockResolvedValue(Response.json({}))
  vi.stubGlobal('fetch', fetch)
  await expect(completeReviewTask(1, 4, null, 'A', { expected_due_at: '2026-12-01T12:00:00Z' })).rejects.toThrow()
  await completeReviewTask(1, 4, null, 'A', { expected_due_at: '2026-12-08T12:00:00Z' })
  const original = JSON.parse(fetch.mock.calls[0][1].body)
  expect(original.expected_due_at).toBe('2026-12-01T12:00:00Z')
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual(original)
})

it('keeps explicit false, null and unknown help distinct across both review APIs', async () => {
  const fetch = vi.fn(async (_path: string, _init: RequestInit) => Response.json({}))
  vi.stubGlobal('fetch', fetch)
  const facts = { used_hint: false, answer_revealed_before_attempt: false }
  await completeReviewTask(1, 4, null, 'A', facts)
  await reviewWrongQuestion(2, 4, 'hard', { user_answer: 'A', ...facts })
  await completeReviewTask(3, 4, null, '', { used_hint: null, answer_revealed_before_attempt: true })
  await completeReviewTask(4, 4)
  const bodies = fetch.mock.calls.map(([, init]) => JSON.parse(String(init.body)))
  for (const body of bodies.slice(0, 2)) expect(body).toMatchObject({ user_answer: 'A', ...facts })
  expect(bodies[2]).toMatchObject({ used_hint: null, answer_revealed_before_attempt: true })
  expect(bodies[3]).not.toHaveProperty('used_hint')
  expect(bodies[3]).not.toHaveProperty('answer_revealed_before_attempt')
})

it('replays a pre-upgrade attempt without retroactively claiming no help or a pre-reveal answer', async () => {
  const fetch = vi.fn().mockRejectedValueOnce(new TypeError('response lost')).mockResolvedValue(Response.json({}))
  vi.stubGlobal('fetch', fetch)
  await expect(completeReviewTask(1, 4, null, 'A')).rejects.toThrow()
  await completeReviewTask(1, 4, null, 'A', { used_hint: false, answer_revealed_before_attempt: false })
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual(JSON.parse(fetch.mock.calls[0][1].body))
})
