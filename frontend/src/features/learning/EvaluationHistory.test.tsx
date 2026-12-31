import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { EvaluationHistory } from './EvaluationHistory'
import type { OutputEvalResult } from '../../services/learningApi'

const roots: ReturnType<typeof createRoot>[] = []
afterEach(() => { roots.forEach(root => act(() => root.unmount())); roots.length = 0; document.body.innerHTML = '' })
function render(result: OutputEvalResult, onRevise = vi.fn()) {
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  roots.push(root)
  act(() => root.render(<EvaluationHistory latest={result} onRevise={onRevise} />))
  return host
}
const result: OutputEvalResult = {
  task_id: 1, task_title: 'Vectors', score: 72, verdict: '接近通过',
  output_text: 'My own explanation', rubric: 'Accuracy', strengths: ['Clear'], gaps: ['Missing example'], next_actions: ['Try one'],
  chapter_title: 'Vectors', grounding: 'chapter_text', created_at: '2026-10-15T08:00:00Z',
}

it('shows saved answer, all feedback and source scope in a collapsed history entry', () => {
  const host = render(result)
  expect(host.querySelector('details')?.open).toBe(false)
  expect(host.textContent).toContain('72')
  for (const text of ['My own explanation', 'Clear', 'Missing example', 'Try one', 'Vectors', 'Accuracy']) {
    expect(host.textContent).toContain(text)
  }
})

it('revises with the exact prior answer and rubric', () => {
  const callback = vi.fn()
  const host = render(result, callback)
  act(() => host.querySelector('button')!.click())
  expect(callback).toHaveBeenCalledWith('My own explanation', 'Accuracy')
})

it('makes missing legacy answers explicit and does not offer an empty revision', () => {
  const host = render({ ...result, output_text: null, grounding: null })
  expect(host.textContent).toContain('这次评估没有保存原回答')
  expect(host.querySelector('button')).toBeNull()
})

it('shows an ungraded answer without claiming the reference has been checked',()=>{
  const host = render({...result,score:null,verdict:null,feedback_status:'unavailable',strengths:[],gaps:[],next_actions:[]})
  expect(host.textContent).toContain('未评分')
  expect(host.textContent).toContain('My own explanation')
  expect(host.textContent).not.toContain('对照了')
})
