import { beforeEach, expect, it } from 'vitest'
import { displayMotivationQuote } from './MotivationQuoteContent'
import type { MotivationQuote } from '../services/motivationApi'

beforeEach(() => { localStorage.clear() })

function preset(content: string): MotivationQuote {
  return { id: 9, content, author: 'Anonymous', source_type: 'preset', created_at: null }
}

it('applies the same Chinese translation to an old English preset on both pages', () => {
  const rendered = displayMotivationQuote(
    preset('Discipline is the bridge between goals and accomplishment.'), 'zh-CN'
  )
  expect(rendered.content).toBe('自律是连接目标与成果的桥梁。')
  expect(rendered.author).toBe('佚名')
})

it('localizes old Chinese presets after switching the UI to English', () => {
  const result = displayMotivationQuote(preset('你比想象中更接近答案。'), 'en-US')
  expect(result.content).toBe('You are closer to the answer than you think.')
  expect(result.author).toBe('Anonymous')
})

it('never transforms custom quotations or AI-generated user content', () => {
  for (const source_type of ['custom','ai']) {
    const quote = { ...preset('Focus on progress'),source_type }
    expect(displayMotivationQuote(quote,'zh-CN').content).toBe('Focus on progress')
  }
})
