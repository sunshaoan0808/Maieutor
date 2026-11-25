import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { StudySession } from '../cards/StudySession'
import { reviewAnkiCard } from '../../services/ankiApi'
import { reviewCounts } from './reviewFeedback'

vi.mock('../../services/ankiApi', () => ({ beginAnkiReview: vi.fn(), reviewAnkiCard: vi.fn() }))
vi.mock('../../ui', () => ({
  Badge: ({children}: any) => <span>{children}</span>,
  Button: ({children, ...props}: any) => <button {...props}>{children}</button>,
  IconButton: ({children, label, ...props}: any) => <button aria-label={label} {...props}>{children}</button>,
  Kbd: ({children}: any) => <span>{children}</span>,
  ProgressBar: () => null,
  toast: {error: vi.fn()},
}))

let root: Root
let host: HTMLDivElement
beforeEach(() => { Object.assign(globalThis, {IS_REACT_ACT_ENVIRONMENT: true}); host = document.createElement('div'); document.body.append(host); root = createRoot(host) })
afterEach(() => { act(() => root.unmount()); host.remove(); vi.useRealTimers(); vi.clearAllMocks() })
const key = (value: string) => window.dispatchEvent(new KeyboardEvent('keydown', {key: value, bubbles: true}))

describe('F4 review feedback', () => {
  it('counts hard as remembered and keeps effort separate', () => {
    expect(reviewCounts([1, 3, 4, 5])).toEqual({remembered: 3, effort: 1, missed: 1})
  })

  it('shows saved due before advancing, lets a grade hotkey skip without resubmitting', async () => {
    vi.useFakeTimers()
    vi.mocked(reviewAnkiCard).mockResolvedValue({id: 1, due_at: '2027-01-01T12:00:00Z'} as any)
    await act(async () => { root.render(<StudySession queue={[{id: 1, front: 'Question', back: 'Answer', source: 'manual'} as any]} onExit={() => {}} />) })
    await act(async () => { key(' ') })
    await act(async () => { key('2') })
    expect(host.querySelector('[role="status"]')?.textContent).toContain('记下了')
    expect(host.textContent).not.toContain('这一轮做完了')
    await act(async () => { key('3') })
    expect(host.textContent).toContain('这一轮做完了')
    expect(document.querySelector('[data-feedback="result"]')?.textContent).toContain('答对了 1')
    expect(reviewAnkiCard).toHaveBeenCalledTimes(1)
    await act(async () => { vi.advanceTimersByTime(1200) })
    expect(reviewAnkiCard).toHaveBeenCalledTimes(1)
  })
})
