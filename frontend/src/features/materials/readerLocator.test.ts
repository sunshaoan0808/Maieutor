import { describe, expect, it } from 'vitest'
import { encodeLocator, isEpubLocator, isPdfLocator, normalizeRects, parseLocator } from './readerLocator'

  it('按页面原点归一化，而不是视口坐标', () => {
    const rect = new DOMRect(340, 507, 56, 14)
    // 页面左上角在 (300, 500)、宽 280、高 400
    const [only] = normalizeRects([rect], 280, 400, { left: 300, top: 500 })
    expect(only[0]).toBeCloseTo(40 / 280, 4)
    expect(only[1]).toBeCloseTo(7 / 400, 4)
    expect(only[2]).toBeCloseTo(56 / 280, 4)
    expect(only[3]).toBeCloseTo(14 / 400, 4)
  })

  it('页面原点偏移时不会把整条矩形丢掉', () => {
    const rect = new DOMRect(1000, 900, 80, 16)
    const rects = normalizeRects([rect], 300, 400, { left: 980, top: 880 })
    expect(rects).toHaveLength(1)
    expect(rects[0][0]).toBeCloseTo(20 / 300, 4)
  })

describe('readerLocator', () => {
  it('编解码 EPUB 定位（spine + 章节内比例 + CFI）', () => {
    const raw = encodeLocator({
      v: 1,
      k: 'epub',
      s: 7,
      f: 0.4213,
      c: 'epubcfi(/6/16!/4/2,/1:0,/1:9)',
    })
    const parsed = parseLocator(raw)
    expect(parsed).toEqual({
      v: 1,
      k: 'epub',
      s: 7,
      f: 0.4213,
      c: 'epubcfi(/6/16!/4/2,/1:0,/1:9)',
    })
    expect(parsed && isEpubLocator(parsed)).toBe(true)
    expect(parsed && isPdfLocator(parsed)).toBe(false)
  })

  it('编解码 PDF 定位（页码 + 归一化矩形）', () => {
    const raw = encodeLocator({ v: 1, k: 'pdf', p: 80, r: [[0.1, 0.2, 0.3, 0.05]] })
    const parsed = parseLocator(raw)
    expect(parsed).toEqual({ v: 1, k: 'pdf', p: 80, r: [[0.1, 0.2, 0.3, 0.05]] })
    expect(parsed && isPdfLocator(parsed)).toBe(true)
  })

  it('坏数据一律当没有定位，不让阅读器崩', () => {
    expect(parseLocator(null)).toBeNull()
    expect(parseLocator('')).toBeNull()
    expect(parseLocator('not json')).toBeNull()
    expect(parseLocator('{"v":2,"k":"epub","s":1}')).toBeNull()
    expect(parseLocator('{"v":1,"k":"scroll","s":1}')).toBeNull()
    expect(parseLocator('{"v":1,"k":"epub"}')).toBeNull()
    expect(parseLocator('{"v":1,"k":"pdf","p":0}')).toBeNull()
  })

  it('矩形只留视口内的部分并切开连续块', () => {
    const rects = normalizeRects(
      [
        { left: -20, top: 10, width: 60, height: 8 } as DOMRect,
        { left: 200, top: 10, width: 40, height: 8 } as DOMRect,
        { left: 260, top: 10, width: 30, height: 8 } as DOMRect,
        { left: 10, top: 30, width: 0, height: 8 } as DOMRect,
      ],
      400,
      800,
    )
    // 越界的左边界被裁到 0；零宽矩形直接丢弃
    expect(rects).toEqual([
      [0, 0.0125, 0.1, 0.01],
      [0.5, 0.0125, 0.1, 0.01],
      [0.65, 0.0125, 0.075, 0.01],
    ])
  })

  it('矩形坐标落在 0..1 之间', () => {
    const rects = normalizeRects(
      [{ left: 380, top: 790, width: 80, height: 40 } as DOMRect],
      400,
      800,
    )
    const [x, y, w, h] = rects[0]
    expect(x).toBeGreaterThanOrEqual(0)
    expect(y).toBeGreaterThanOrEqual(0)
    expect(x + w).toBeLessThanOrEqual(1)
    expect(y + h).toBeLessThanOrEqual(1)
  })
})
