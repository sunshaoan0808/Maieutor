import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { StudySession } from './StudySession'
import { TooltipProvider } from '../../ui'
import { setApiSessionUser } from '../../services/sessionScope'
import type { AnkiCardItem } from '../../services/ankiApi'

const card: AnkiCardItem = { id: 42, front: '极限的定义', back: 'ε-δ', source: 'manual', interval_days: 1, ease_factor: 2.5, repetitions: 1, last_quality: 4 }

let root: Root | null = null
let host: HTMLDivElement

beforeEach(() => {
  localStorage.clear()
  setApiSessionUser(7)
  vi.stubGlobal('matchMedia', () => ({ matches: true }))
  host = document.createElement('div')
  document.body.appendChild(host)
})

afterEach(() => {
  act(() => root?.unmount())
  root = null
  host.remove()
  vi.unstubAllGlobals()
  setApiSessionUser(null)
})

async function reviewOnce(quality: number) {
  act(() => {
    root = createRoot(host)
    root.render(
      <TooltipProvider>
        <StudySession queue={[card]} onExit={() => {}} />
      </TooltipProvider>,
    )
  })
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: ' ' }))
  })
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: String(quality >= 4 ? 3 : 1) }))
    await new Promise(resolve => setTimeout(resolve, 10))
  })
  act(() => root?.unmount())
  root = null
}

it('reviews the same card again later as a new attempt', async () => {
  const fetch = vi.fn(async () => new Response(JSON.stringify(card), { headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetch)

  await reviewOnce(4)
  await reviewOnce(1)

  expect(fetch).toHaveBeenCalledTimes(2)
  const bodies = fetch.mock.calls.map(call => JSON.parse(String((call as unknown as [string, RequestInit])[1].body)))
  expect(bodies[0].quality).not.toBe(bodies[1].quality)
  expect(bodies[0].attempt_id).not.toBe(bodies[1].attempt_id)
})
