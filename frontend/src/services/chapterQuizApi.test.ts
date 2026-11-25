import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setApiSessionUser } from './sessionScope'
import { startChapterQuiz } from './chapterQuizApi'

beforeEach(() => setApiSessionUser(7))
afterEach(() => { vi.unstubAllGlobals(); setApiSessionUser(null) })

it('recovers a persisted failed attempt from a retryable HTTP 503 without inventing a grade', async () => {
  const failed = {id:15, status:'generation_failed', score:null, questions:[], result:null}
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(failed), {
    status:503, headers:{'Content-Type':'application/json'},
  })))
  expect(await startChapterQuiz(3, '00000000-0000-4000-8000-000000000015')).toEqual(failed)
})

it('does not reinterpret a generic outage as a saved quiz', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('Unavailable', {status:503})))
  await expect(startChapterQuiz(3, '00000000-0000-4000-8000-000000000015')).rejects.toThrow()
})
