import { describe, expect, it } from 'vitest'
import {
  anchorDrifted,
  buildReadingAnchor,
  contentFingerprint,
  relocateOffset,
} from './readingAnchor'

const BODY = [
  '第一章 总论',
  '钢网的设计厚度应当与焊盘面积匹配，这是最基础的一条。',
  '第二章 工艺',
  '印刷机的刮刀角度会直接影响下锡量，需要逐台标定。',
  '第三章 检验',
  '同一条钢网的设计如果重复出现，说明这里在讲通用规则。',
].join('\n')

describe('readingAnchor', () => {
  it('fingerprints the text and notices when the body changes', () => {
    const hash = contentFingerprint(BODY)
    expect(hash).toMatch(/^[0-9a-f]{8}$/)
    expect(contentFingerprint(BODY)).toBe(hash)
    expect(contentFingerprint(BODY + '新增一段')).not.toBe(hash)
  })

  it('captures a quote with its surrounding context', () => {
    const offset = BODY.indexOf('印刷机的刮刀角度')
    const anchor = buildReadingAnchor(BODY, offset)
    expect(anchor).not.toBeNull()
    expect(anchor!.quote.startsWith('印刷机的刮刀角度')).toBe(true)
    expect(anchor!.quote_prefix).toContain('第二章')
    expect(anchor!.content_hash).toBe(contentFingerprint(BODY))
  })

  it('does not report drift when the hash matches', () => {
    const anchor = buildReadingAnchor(BODY, 10)!
    expect(anchorDrifted(BODY, anchor)).toBe(false)
    expect(anchorDrifted(BODY + '追加', anchor)).toBe(true)
    expect(anchorDrifted(BODY, null)).toBe(false)
  })

  it('relocates by quote when the body was re-parsed elsewhere', () => {
    const oldOffset = BODY.indexOf('印刷机的刮刀角度')
    const anchor = buildReadingAnchor(BODY, oldOffset)!
    // 前面插了一段，旧偏移整体后移
    const reflowed = '新增的版权页说明\n\n' + BODY
    const shifted = relocateOffset(reflowed, { ...anchor, offset: oldOffset })
    expect(shifted).toBe(reflowed.indexOf('印刷机的刮刀角度'))
    expect(shifted).not.toBe(oldOffset)
  })

  it('prefers the occurrence whose surrounding context matches', () => {
    const repeated = '重复句。\n甲段落\n重复句。\n乙段落\n重复句。\n丙段落\n'
    const anchor = {
      offset: repeated.indexOf('重复句。'),
      quote: '重复句。',
      quote_prefix: '乙段落',
      quote_suffix: '丙段落',
      content_hash: 'deadbeef',
    }
    expect(relocateOffset(repeated, anchor)).toBe(repeated.lastIndexOf('重复句。'))
  })

  it('falls back to null when the quote is gone', () => {
    const anchor = buildReadingAnchor(BODY, 10)!
    expect(relocateOffset('完全不同的正文', anchor)).toBeNull()
    expect(relocateOffset('', anchor)).toBeNull()
    expect(relocateOffset(BODY, { offset: 3, quote: null })).toBeNull()
  })
})
