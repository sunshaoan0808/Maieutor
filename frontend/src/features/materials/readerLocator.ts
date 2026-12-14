/**
 * readerLocator —— 阅读器跨视图定位的编解码。
 *
 * 三种渲染视图的坐标体系完全不同：
 *   - 文字重排（txt/md/docx/pdf 重排）：字符偏移，沿用老记录（locator 为 null）
 *   - PDF 画布：页码 + 页面内归一化矩形（0..1，相对渲染页宽高）
 *   - EPUB iframe：spine 序号 + 章节 CFI + 章节内比例
 * 后端只存字符串，前端在这里统一解析，坏数据一律当作 null 处理。
 */

/** [x, y, w, h]，都已归一化到 0..1，原点是渲染页左上角。 */
export type ReaderRect = readonly [number, number, number, number]

export interface EpubLocator {
  v: 1
  k: 'epub'
  /** spine 序号 */
  s: number
  /** 章节内 CFI，可选（老数据/粗略定位） */
  c?: string
  /** 章节内滚动比例 0..1，CFI 缺失时用它兜底 */
  f?: number
}

export interface PdfLocator {
  v: 1
  k: 'pdf'
  /** 页码，从 1 开始 */
  p: number
  /** 选区矩形；书签可能没有 */
  r?: ReaderRect[]
}

export type ReaderLocator = EpubLocator | PdfLocator

export function parseLocator(raw?: string | null): ReaderLocator | null {
  if (!raw) return null
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    return null
  }
  if (!value || typeof value !== 'object') return null
  const candidate = value as Record<string, unknown>
  if (candidate.v !== 1) return null

  if (candidate.k === 'epub') {
    const s = candidate.s
    if (typeof s !== 'number' || !Number.isFinite(s) || s < 0) return null
    const out: EpubLocator = { v: 1, k: 'epub', s: Math.floor(s) }
    if (typeof candidate.c === 'string' && candidate.c.startsWith('epubcfi(')) out.c = candidate.c
    if (typeof candidate.f === 'number' && candidate.f >= 0 && candidate.f <= 1) out.f = candidate.f
    return out
  }

  if (candidate.k === 'pdf') {
    const p = candidate.p
    if (typeof p !== 'number' || !Number.isFinite(p) || p < 1) return null
    const out: PdfLocator = { v: 1, k: 'pdf', p: Math.floor(p) }
    if (Array.isArray(candidate.r)) {
      const rects = candidate.r.filter(isRect)
      if (rects.length > 0) out.r = rects
    }
    return out
  }

  return null
}

function isRect(value: unknown): value is ReaderRect {
  if (!Array.isArray(value) || value.length !== 4) return false
  return value.every((n) => typeof n === 'number' && Number.isFinite(n) && n >= -0.01 && n <= 1.01)
}

export function encodeLocator(locator: ReaderLocator): string {
  return JSON.stringify(locator)
}

export function isEpubLocator(locator: ReaderLocator | null): locator is EpubLocator {
  return locator?.k === 'epub'
}

export function isPdfLocator(locator: ReaderLocator | null): locator is PdfLocator {
  return locator?.k === 'pdf'
}

/** 把一组 DOMRect 归一化成 ReaderRect[]，丢掉零面积和越界项。 */
export function normalizeRects(
  rects: Iterable<DOMRect>,
  width: number,
  height: number,
  origin: { left: number; top: number } = { left: 0, top: 0 },
): ReaderRect[] {
  if (width <= 0 || height <= 0) return []
  const out: ReaderRect[] = []
  for (const rect of rects) {
    if (rect.width <= 0.5 || rect.height <= 0.5) continue
    // getClientRects() 给的是视口坐标，必须先减去渲染页原点再归一化，
    // 否则页面不在 (0,0) 时整块矩形会越界被 clamp 成零面积而整条丢失。
    const x0 = rect.left - origin.left
    const y0 = rect.top - origin.top
    // 归一化后仍要 clamp：选中跨行/超出右边界时 left+width 可能 > 1，渲染会溢出页面。
    const left = clamp01(x0 / width)
    const top = clamp01(y0 / height)
    const right = clamp01((x0 + rect.width) / width)
    const bottom = clamp01((y0 + rect.height) / height)
    const w = right - left
    const h = bottom - top
    if (w <= 0 || h <= 0) continue
    out.push([round4(left), round4(top), round4(w), round4(h)])
  }
  return out
}

function clamp01(n: number) {
  if (!Number.isFinite(n)) return 0
  return Math.min(1, Math.max(0, n))
}

function round4(n: number) {
  return Math.round(n * 10000) / 10000
}
