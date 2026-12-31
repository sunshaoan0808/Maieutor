/* ---------------------------------------------------------------------------
   课时页 ↔ 阅读器共用的字符偏移定位。

   阅读器把高亮 / 批注 / 书签存在材料全文的字符偏移上；课时页拿到的只是本章
   正文（`chapter.content`）+ 本章在全文里的起点（后端 `source_start`）。于是
   课时页的划线必须先「在本章正文里找到引文」，再加上 `source_start`，才能和
   阅读器里标过的位置对上。

   reflow 只动换行和空白，所以匹配时把两边空白都折成单空格，再映射回原始下标。
   ------------------------------------------------------------------------- */

export interface OffsetRange {
  /** 引文在传入文本里的起始下标 */
  start: number
  /** 引文在传入文本里的结束下标（不含） */
  end: number
}

interface NormalizedText {
  text: string
  /** 归一化后第 i 个字符在原始文本里的下标 */
  map: number[]
}

export function normalizeWithMap(raw: string): NormalizedText {
  // 空白全部丢掉：reflow 会把换行折成空格、也会删掉行尾空格，两边保留任何一个
  // 空白都可能对不上；下标映射仍然指回原始文本，所以定位是精确的。
  let text = ''
  const map: number[] = []
  for (let index = 0; index < raw.length; index += 1) {
    const char = raw[index]
    if (/\s/.test(char)) continue
    text += char
    map.push(index)
  }
  return { text, map }
}

export function normalizeQuote(quote: string): string {
  return normalizeWithMap(quote).text
}

/**
 * 在本章正文里定位一段引文，返回原始文本下标。
 *
 * 引文可能被 reflow 改过空白（换行折成空格），也可能跨段；匹配在归一化文本上
 * 做，命中后再映射回原始下标。找不到返回 null，绝不猜位置。
 */
export function findQuoteRange(haystack: string, quote: string, from = 0): OffsetRange | null {
  const needle = normalizeQuote(quote)
  if (!needle || !haystack) return null
  const normalized = normalizeWithMap(haystack)
  // `from` 是原始文本下标，归一化文本里没有空白，得先换算成归一化下标。
  let searchFrom = 0
  if (from > 0) {
    const limit = Math.min(from, haystack.length)
    for (let index = 0; index < limit; index += 1) {
      if (!/\s/.test(haystack[index])) searchFrom += 1
    }
  }
  const hit = normalized.text.indexOf(needle, searchFrom)
  if (hit < 0) return null
  const start = normalized.map[hit]
  const end = normalized.map[hit + needle.length - 1] + 1
  return { start, end }
}

/**
 * 每个正文段落在本章正文里的起始偏移，用于「断点 / 书签」把滚动位置换算成
 * 与阅读器一致的字符偏移。找不到的段落继承上一段的偏移（不退化成 0）。
 */
export function blockOffsets(texts: string[], chapterText: string): number[] {
  const offsets: number[] = []
  let cursor = 0
  let carry = 0
  for (const raw of texts) {
    const quote = raw.trim()
    if (!quote) {
      offsets.push(carry)
      continue
    }
    const hit = findQuoteRange(chapterText, quote, cursor)
    if (hit) {
      carry = hit.start
      cursor = hit.end
    }
    offsets.push(carry)
  }
  return offsets
}

/** 偏移是否落在本章 [start, start + length) 之内。 */
export function withinChapter(offset: number | null | undefined, start: number | null | undefined, length: number): boolean {
  if (offset == null || start == null || offset < 0) return false
  return offset >= start && offset < start + Math.max(length, 1)
}

/** 在 blockOffsets 里找最接近目标偏移的段落下标，用于「跳到这本书上次读到的位置」。 */
export function nearestBlock(offsets: number[], target: number | null | undefined): number {
  if (!offsets.length || target == null) return 0
  let best = 0
  let bestDistance = Number.POSITIVE_INFINITY
  offsets.forEach((offset, index) => {
    const distance = Math.abs(offset - target)
    if (distance < bestDistance) {
      bestDistance = distance
      best = index
    }
  })
  return best
}
