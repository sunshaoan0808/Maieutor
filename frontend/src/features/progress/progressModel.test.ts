import { describe, expect, it } from 'vitest'
import { chaptersOf, normalizeWeights, pct, sameWeights } from './progressModel'

describe('normalizeWeights', () => {
  it('scales weights to sum to one', () => {
    expect(normalizeWeights({ chapter: 1, quiz: 1, wrong: 1, output: 1 })).toEqual({ chapter: 0.25, quiz: 0.25, wrong: 0.25, output: 0.25 })
  })

  it('leaves all-zero weights untouched', () => {
    const zero = { chapter: 0, quiz: 0, wrong: 0, output: 0 }
    expect(normalizeWeights(zero)).toBe(zero)
  })
})

describe('sameWeights', () => {
  it('compares every field', () => {
    expect(sameWeights({ chapter: 0.4, quiz: 0.25, wrong: 0.2, output: 0.15 }, { chapter: 0.4, quiz: 0.25, wrong: 0.2, output: 0.15 })).toBe(true)
    expect(sameWeights({ chapter: 0.4, quiz: 0.25, wrong: 0.2, output: 0.15 }, { chapter: 0.4, quiz: 0.25, wrong: 0.2, output: 0.1 })).toBe(false)
  })
})

describe('pct', () => {
  it('rounds and clamps to 0–100', () => {
    expect(pct(42.6)).toBe(43)
    expect(pct(140)).toBe(100)
    expect(pct(-3)).toBe(0)
    expect(pct(undefined)).toBe(0)
    expect(pct(Number.NaN)).toBe(0)
  })
})

describe('chaptersOf', () => {
  it('reads chapters and drops malformed entries', () => {
    const got = chaptersOf({
      chapters: [
        { title: ' 函数 ', key_points: ['定义域', ''], question_types: ['选择'] },
        null,
        'bad',
        { key_points: 'not-a-list' },
      ],
    })
    expect(got).toEqual([
      { title: '函数', keyPoints: ['定义域'], questionTypes: ['选择'] },
      { title: '未命名章节', keyPoints: [], questionTypes: [] },
    ])
  })

  it('returns nothing without a chapter list', () => {
    expect(chaptersOf(null)).toEqual([])
    expect(chaptersOf({})).toEqual([])
  })
})
