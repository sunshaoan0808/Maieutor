import { describe, expect, it } from 'vitest'
import {
  blockOffsets,
  findQuoteRange,
  nearestBlock,
  normalizeQuote,
  withinChapter,
} from './chapterMarks'

const CHAPTER = [
  '第 1 章 表面组装技术基础',
  '',
  '焊膏的活性，是一种通过化学作用清除金属表面氧化物的能力。',
  '回流焊的峰值温度决定了焊点的金相组织。',
].join('\n')

const BASE = 8_646

describe('findQuoteRange', () => {
  it('在原文本里定位一段引文', () => {
    const hit = findQuoteRange(CHAPTER, '回流焊的峰值温度')
    expect(hit).not.toBeNull()
    expect(CHAPTER.slice(hit!.start, hit!.end)).toBe('回流焊的峰值温度')
  })

  it('引文里的折行空白被归一化后仍能命中', () => {
    const hit = findQuoteRange(CHAPTER, '焊膏的活性，\n  是一种')
    expect(hit).not.toBeNull()
    expect(CHAPTER.slice(hit!.start, hit!.start + 6)).toBe('焊膏的活性，')
  })

  it('跨段引文也能命中', () => {
    const hit = findQuoteRange(CHAPTER, '能力。 回流焊的峰值温度')
    expect(hit).not.toBeNull()
    expect(CHAPTER.slice(hit!.start, hit!.end)).toContain('回流焊的峰值温度')
  })

  it('找不到就返回 null，不乱猜位置', () => {
    expect(findQuoteRange(CHAPTER, '这段话根本不在本章')).toBeNull()
    expect(findQuoteRange(CHAPTER, '   ')).toBeNull()
    expect(findQuoteRange('', '焊膏')).toBeNull()
  })

  it('from 之后才搜索，避免重复引文命中上一处', () => {
    const twice = '重复的句子。中间。重复的句子。'
    const first = findQuoteRange(twice, '重复的句子。')!
    const second = findQuoteRange(twice, '重复的句子。', first.end)!
    expect(second.start).toBeGreaterThan(first.start)
  })
})

describe('normalizeQuote', () => {
  it('折叠所有空白', () => {
    expect(normalizeQuote(' 焊膏 \n\n 活性 ')).toBe('焊膏活性')
  })
})

describe('blockOffsets', () => {
  it('每段给出本章内的真实偏移', () => {
    const offsets = blockOffsets(
      ['第 1 章 表面组装技术基础', '焊膏的活性，是一种通过化学作用清除金属表面氧化物的能力。', '回流焊的峰值温度决定了焊点的金相组织。'],
      CHAPTER,
    )
    expect(offsets[0]).toBe(0)
    expect(CHAPTER.slice(offsets[1], offsets[1] + 5)).toBe('焊膏的活性')
    expect(CHAPTER.slice(offsets[2], offsets[2] + 3)).toBe('回流焊')
  })

  it('找不到的段落继承上一段偏移，不塌回 0', () => {
    const offsets = blockOffsets(['回流焊的峰值温度决定了焊点的金相组织。', '这段不在正文里'], CHAPTER)
    expect(offsets[0]).toBeGreaterThan(0)
    expect(offsets[1]).toBe(offsets[0])
  })
})

describe('withinChapter', () => {
  it('按后端的 source_start 判断归属', () => {
    expect(withinChapter(BASE + 10, BASE, CHAPTER.length)).toBe(true)
    expect(withinChapter(BASE - 1, BASE, CHAPTER.length)).toBe(false)
    expect(withinChapter(BASE + CHAPTER.length, BASE, CHAPTER.length)).toBe(false)
    expect(withinChapter(-1, BASE, CHAPTER.length)).toBe(false)
    expect(withinChapter(100, null, CHAPTER.length)).toBe(false)
  })
})

describe('nearestBlock', () => {
  it('挑最接近的段落', () => {
    expect(nearestBlock([0, 100, 200], 130)).toBe(1)
    expect(nearestBlock([0, 100, 200], 10_000)).toBe(2)
    expect(nearestBlock([], 50)).toBe(0)
    expect(nearestBlock([0, 100], null)).toBe(0)
  })
})
