import { describe, expect, it } from 'vitest'
import { matchPage, normalizeSearchText, SEARCH_HIT_LIMIT } from './pdfSearch'

describe('normalizeSearchText', () => {
  it('collapses the whitespace pdf.js puts between glyph runs', () => {
    expect(normalizeSearchText('  机器\n 学习  是\t什么 ')).toBe('机器 学习 是 什么')
  })

  it('keeps empty input empty', () => {
    expect(normalizeSearchText('   ')).toBe('')
  })
})

describe('matchPage', () => {
  const text = '第一章 机器学习是什么 机器学习就是让程序自己找规律 机器学习'

  it('returns one hit per occurrence, with the page number', () => {
    const hits = matchPage(text, 7, '机器学习')
    expect(hits).toHaveLength(3)
    expect(hits.every(hit => hit.page === 7)).toBe(true)
    expect(hits[0].snippet).toContain('机器学习')
  })

  it('is case-insensitive and accepts a raw query with stray spaces', () => {
    const hits = matchPage('KV Cache 分页', 2, '  kv   cache ')
    expect(hits).toHaveLength(1)
  })

  it('ignores queries shorter than two characters', () => {
    expect(matchPage(text, 1, '机')).toEqual([])
    expect(matchPage(text, 1, '  ')).toEqual([])
  })

  it('marks clipped snippets with an ellipsis on the cut side', () => {
    const hit = matchPage('a'.repeat(60) + '目标词' + 'b'.repeat(60), 1, '目标词')[0]
    expect(hit.snippet.startsWith('…')).toBe(true)
    expect(hit.snippet.endsWith('…')).toBe(true)
  })

  it('honours the per-page hit limit', () => {
    const many = 'ab'.repeat(10)
    expect(matchPage(many, 1, 'ab', 4)).toHaveLength(4)
    expect(matchPage(many, 1, 'ab', SEARCH_HIT_LIMIT)).toHaveLength(10)
  })
})
