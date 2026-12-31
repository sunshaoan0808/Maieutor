import { reflowPdfText } from './pdfText'

export type BilingualParagraph = {
  source: string
  translation: string | null
}

export type BilingualPage = {
  page: number
  endPage?: number
  source: string[]
  translation: string[]
  pairs: BilingualParagraph[]
}

const PAGE_MARK = /^\[?\s*(?:#{1,6}\s*)?第\s*(\d+)\s*页\s*\]?$/
const IMAGE_LINE = /^!\[[^\]]*\]\([^)]*\)$/

function joinBlock(lines: string[]): string {
  return lines.reduce((acc, line) => {
    if (!acc) return line
    const left = acc.slice(-1)
    const right = line.charAt(0)
    const cjk = /[\u3000-\u9fff\uff00-\uffef]/.test(left) && /[\u3000-\u9fff\uff00-\uffef]/.test(right)
    return cjk ? `${acc}${line}` : `${acc} ${line}`
  }, '').replace(/\s+/g, ' ').trim()
}

function parsePageBlocks(text: string): Map<number, string[]> {
  const pages = new Map<number, string[]>()
  let current: number | null = null
  let buffer: string[] = []

  const flush = () => {
    const block = joinBlock(buffer)
    buffer = []
    if (!block || /^\d{1,3}$/.test(block)) return
    if (current == null) return
    pages.get(current)?.push(block)
  }

  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim()
    const pageMatch = line.match(PAGE_MARK)
    if (pageMatch) {
      flush()
      current = Number(pageMatch[1])
      if (!pages.has(current)) pages.set(current, [])
      continue
    }
    if (!line) {
      flush()
      continue
    }
    if (
      IMAGE_LINE.test(line) ||
      /^#{1,6}\s/.test(line) ||
      /^第\s*\d+\s*小节/.test(line)
    ) {
      flush()
      continue
    }
    if (/^\d+\.\s+/.test(line) && buffer.length) flush()
    buffer.push(line)
  }
  flush()
  return pages
}

function cleanSourceBlocks(blocks: string[]): string[] {
  const merged: string[] = []
  for (const raw of blocks) {
    const block = raw.trim()
    if (!block) continue
    const previous = merged[merged.length - 1]
    const continuation =
      /^[a-z(“]/.test(block) ||
      (Boolean(previous) &&
        previous.startsWith('Label ') &&
        /^[A-Z]\s+[A-Za-z/()]+\s+[A-Z]\s+/.test(block)) ||
      (Boolean(previous) && previous.startsWith('Label ') && /^[A-Z]\s/.test(block)) ||
      (Boolean(previous) && /[–—,;:]$/.test(previous.trim())) ||
      (Boolean(previous) && /^[–—]/.test(block.trim())) ||
      (Boolean(previous) &&
        previous.trim().length > 40 &&
        /^\d{1,2}\.\s+/.test(previous) &&
        !/^\d{1,2}\.\s+/.test(block))
    if (previous && continuation) {
      merged[merged.length - 1] = joinBlock([previous, block])
    } else {
      merged.push(block)
    }
  }
  const out: string[] = []
  let pendingHeading = ''
  for (const block of merged) {
    let trimmed = block.trim()
    if (!trimmed) continue
    if (pendingHeading) {
      trimmed = joinBlock([pendingHeading, trimmed])
      pendingHeading = ''
    }
    if (
      /^\d+(?:\.\d+)*\.?\s+[A-Z]/.test(trimmed) &&
      trimmed.length <= 140 &&
      !endsSentence(trimmed)
    ) {
      pendingHeading = trimmed
      continue
    }
    const previous = out[out.length - 1]
    if (
      previous &&
      previous.length <= 40 &&
      !endsSentence(previous) &&
      !/^References$/i.test(previous) &&
      !/^\d+\.\s/.test(trimmed)
    ) {
      out[out.length - 1] = joinBlock([previous, trimmed])
      continue
    }
    const numbered = trimmed.match(/^(\d{1,2})\.\s+/)
    if (numbered) {
      const next = Number(numbered[1]) + 1
      const pieces = trimmed.split(new RegExp(`\\s+(?=${next}\\.\\s+[A-Z])`))
      out.push(...pieces.map(piece => piece.trim()).filter(Boolean))
      continue
    }
    if (/^References\b/.test(trimmed)) {
      const rest = trimmed.replace(/^References\s+/, '').trim()
      if (/^\d+\.\s+/.test(rest)) {
        out.push('References', ...rest.split(/\s+(?=\d{1,2}\.\s+[A-Z])/).map(piece => piece.trim()).filter(Boolean))
        continue
      }
    }
    out.push(trimmed)
    continue
  }
  if (pendingHeading) out.push(pendingHeading)
  return out.filter(Boolean)
}

function splitEnglishSentences(block: string): string[] {
  const text = block.trim()
  if (!text) return []
  const referenceEntry = /^\d{1,2}\.\s+(?:[A-Z]\.\s*[A-Z]?|[A-Z][a-z]+,\s*[A-Z]\.)/.test(text)
  if (/^\d+(?:\.\d+)*\.\s+/.test(text) && (text.length <= 140 || referenceEntry)) return [text]
  if (!/[.!?]/.test(text)) return [text]

  const tokens: string[] = []
  const stash = (value: string, pattern: RegExp) =>
    value.replace(pattern, match => {
      tokens.push(match)
      return `\u0000${tokens.length - 1}\u0000`
    })

  let work = text
  work = work.replace(/^(\d+(?:\.\d+)*)\.(?=\s)/, '$1\u0003')
  work = work.replace(/^(Fig\s+\d+)\./, '$1\u0002')
  work = work.replace(/^(Table\s+[IVXLCDM]+)\./, '$1\u0002')
  work = stash(work, /\b(?:Figs?|Eqs?|Nos?|Refs?|Vol|Dr|Mr|Mrs|Ms|Prof|vs|wt|approx|ca|cf|dev|Std|min|max|avg|pp|edn|eds?|al)\./gi)
  work = stash(work, /\b(?:e\.g|i\.e|et al|P\.O|U\.S)\./g)
  work = stash(work, /(?<!Table )(?<!°)\b[A-Z]\./g)
  work = work.replace(/(\d)\.(?=\d)/g, '$1\u0001')

  return work
    .split(/(?<=[.!?])\s+/)
    .map(part =>
      part
        .replace(/\u0001/g, '.')
        .replace(/\u0002/g, '.')
        .replace(/\u0003/g, '.')
        .replace(/\u0000(\d+)\u0000/g, (_, index: string) => tokens[Number(index)] ?? '')
        .trim(),
    )
    .filter(Boolean)
}

function endsSentence(text: string): boolean {
  return /[。！？.!?]["”’)\]]?$/.test(text.trim())
}

function isShortLabel(text: string): boolean {
  return text.trim().length <= 8 && !/[。！？.!?]/.test(text)
}

function parseTranslationBlocks(
  text: string,
): Map<number, { blocks: string[]; units: string[]; blockUnits: string[][] }> {
  const pages = new Map<number, { blocks: string[]; units: string[]; blockUnits: string[][] }>()
  const sections = new Map<number, string>()
  const marker = /^\[?\s*(?:#{1,6}\s*)?第\s*(\d+)\s*页\s*\]?\s*$/gm
  let current: number | null = null
  let last = 0
  for (let match = marker.exec(text); match; match = marker.exec(text)) {
    if (current != null) sections.set(current, text.slice(last, match.index))
    current = Number(match[1])
    last = marker.lastIndex
  }
  if (current != null) sections.set(current, text.slice(last))
  if (!sections.size) return pages

  const rawPages = new Map<number, Array<{ kind: 'heading' | 'text' | 'table'; text: string }>>()
  const emailBlock = /(?:通讯作者|Corresponding\s+Author|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,})/i
  for (const [page, section] of sections) {
    const lines: Array<{ text: string; blankBefore: boolean }> = []
    let blankBefore = false
    for (const rawLine of section.split(/\r?\n/)) {
      const line = rawLine.replace(/\[第\s*\d+\s*页\]/g, '').trim()
      if (!line) {
        blankBefore = true
        continue
      }
      if (/^\d{1,3}$/.test(line) || IMAGE_LINE.test(line) || /^-{3,}$/.test(line)) continue
      lines.push({ text: line, blankBefore })
      blankBefore = false
    }

    const rawBlocks: Array<{ kind: 'heading' | 'text' | 'table'; text: string }> = []
    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index].text
      if (/^#{1,6}\s+/.test(line)) continue
      if (line.startsWith('|')) {
        const rows: string[] = []
        while (index < lines.length && lines[index].text.startsWith('|')) {
          rows.push(lines[index].text)
          index += 1
        }
        index -= 1
        rawBlocks.push({ kind: 'table', text: rows.join('\n') })
        continue
      }
      const previous = rawBlocks[rawBlocks.length - 1]
      if (
        previous?.kind === 'text' &&
        !lines[index].blankBefore &&
        !endsSentence(previous.text) &&
        !isShortLabel(line) &&
        !/^\d+[.\s、]/.test(line)
      ) {
        previous.text = joinBlock([previous.text, line])
        continue
      }
      rawBlocks.push({ kind: 'text', text: line })
    }

    // Fold short heading-like lines into the paragraph that follows them, so
    // a translated section heading travels with its body paragraph.
    for (let index = 0; index < rawBlocks.length - 1; index += 1) {
      const current = rawBlocks[index]
      const next = rawBlocks[index + 1]
      const looksHeading =
        /^\d+(?:\.\d+)*\.?\s+/.test(current.text) ||
        (current.text.length <= 20 && !/[，,、]/.test(current.text))
      if (
        current.kind === 'text' &&
        next.kind === 'text' &&
        !endsSentence(current.text) &&
        looksHeading &&
        !emailBlock.test(current.text)
      ) {
        next.text = joinBlock([current.text, next.text])
        rawBlocks.splice(index, 1)
        index -= 1
      }
    }

    // Reference lists often arrive as one block with several entries glued
    // together. Split them so each entry pairs with its source counterpart.
    for (let index = rawBlocks.length - 1; index >= 0; index -= 1) {
      const block = rawBlocks[index]
      if (block.kind !== 'text') continue
      const text = block.text
      const numberedList = /^(?:参考文献\s+)?\d{1,2}\.\s+[A-Z]/.test(text)
      if (!numberedList) continue
      const pieces: string[] = []
      let rest = text
      const heading = rest.match(/^参考文献\s+/)
      if (heading) {
        pieces.push('参考文献')
        rest = rest.slice(heading[0].length)
      }
      const entries = rest.split(/\s+(?=\d{1,2}\.\s+[A-Z])/).map(piece => piece.trim()).filter(Boolean)
      if (entries.length <= 1 && !heading) continue
      pieces.push(...entries)
      rawBlocks.splice(index, 1, ...pieces.map(pieceText => ({ kind: 'text' as const, text: pieceText })))
    }
    rawPages.set(page, rawBlocks)
  }

  // Page boundaries are kept separate: source and translation pages tend to
  // break at the same place, and merging across pages made a block disappear
  // from the chapter that actually owns it.
  for (const [, rawBlocks] of rawPages) {
    for (let index = rawBlocks.length - 1; index >= 0; index -= 1) {
      if (rawBlocks[index].text.length <= 160 && emailBlock.test(rawBlocks[index].text)) {
        rawBlocks.splice(index, 1)
      }
    }
  }

  for (const [page, rawBlocks] of rawPages) {
    const blocks: string[] = []
    const units: string[] = []
    const blockUnits: string[][] = []
    for (const block of rawBlocks) {
      blocks.push(block.text)
      const ownUnits: string[] = []
      if (block.kind !== 'text') {
        ownUnits.push(block.text)
      } else {
        const sentences = block.text.match(/[^。！？]+[。！？]*/g) ?? []
        for (const sentence of sentences) {
          const trimmed = sentence.trim()
          if (trimmed) ownUnits.push(trimmed)
        }
      }
      units.push(...ownUnits)
      blockUnits.push(ownUnits)
    }
    pages.set(page, { blocks, units, blockUnits })
  }
  return pages
}

function fallbackTranslationPages(
  pages: Map<number, { blocks: string[]; units: string[]; blockUnits: string[][] }>,
  sourceHeadingNums: Set<string>,
) {
  const kept = new Map<number, { blocks: string[]; units: string[]; blockUnits: string[][] }>()
  for (const [page, data] of pages) {
    const blocks: string[] = []
    const blockUnits: string[][] = []
    data.blocks.forEach((block, index) => {
      const number = headingNumberOf(block)
      if (number && !sourceHeadingNums.has(number)) return
      blocks.push(block)
      blockUnits.push(data.blockUnits[index] ?? [block])
    })
    kept.set(page, { blocks, units: blockUnits.flat(), blockUnits })
  }
  return kept
}

function alignPairsToBlocks(
  sourceBlocks: string[],
  translationBlocks: string[],
  blockUnits: string[][],
): BilingualParagraph[] {
  const sourceUnits: string[] = []
  const unitBlockIds: number[] = []
  sourceBlocks.forEach((block, blockId) => {
    for (const unit of splitEnglishSentences(block)) {
      if (!unit) continue
      sourceUnits.push(unit)
      unitBlockIds.push(blockId)
    }
  })
  if (!translationBlocks.length) {
    return sourceBlocks.map(block => ({ source: block, translation: null }))
  }
  if (!sourceUnits.length) return []

  const sourceLengths = sourceUnits.map(unit => unit.length)
  const sourcePrefix = [0]
  for (const length of sourceLengths) sourcePrefix.push(sourcePrefix[sourcePrefix.length - 1] + length)
  const totalSource = sourcePrefix[sourcePrefix.length - 1]
  const totalTranslation = translationBlocks.reduce((sum, block) => sum + block.length, 0)
  if (!totalSource || !totalTranslation) {
    return sourceBlocks.map(block => ({ source: block, translation: null }))
  }

  const blockCount = translationBlocks.length
  const unitCount = sourceUnits.length
  const averageUnitLength = totalSource / unitCount
  const dp: number[][] = Array.from({ length: blockCount + 1 }, () =>
    new Array<number>(unitCount + 1).fill(Number.POSITIVE_INFINITY),
  )
  const action: Array<Array<{ kind: 'pair' | 'skipBlock' | 'skipSource'; start: number } | null>> =
    Array.from({ length: blockCount + 1 }, () => new Array(unitCount + 1).fill(null))
  dp[0][0] = 0
  for (let j = 0; j <= blockCount; j += 1) {
    const expectedUnits = j < blockCount ? blockUnits[j]?.length ?? 1 : 1
    const expectedSource = expectedUnits * averageUnitLength
    const maxTake = Math.max(8, expectedUnits + 8)
    for (let i = 0; i <= unitCount; i += 1) {
      const current = dp[j][i]
      if (!Number.isFinite(current)) continue
      if (i < unitCount) {
        const next = current + 3
        if (next < dp[j][i + 1]) {
          dp[j][i + 1] = next
          action[j][i + 1] = { kind: 'skipSource', start: i }
        }
      }
      if (j >= blockCount) continue
      const skipCost = current + 3
      if (skipCost < dp[j + 1][i]) {
        dp[j + 1][i] = skipCost
        action[j + 1][i] = { kind: 'skipBlock', start: i }
      }
      const limit = Math.min(unitCount - i, maxTake)
      for (let take = 1; take <= limit; take += 1) {
        const sourceChars = sourcePrefix[i + take] - sourcePrefix[i]
        const lengthCost =
          sourceChars <= 20
            ? 0
            : 0.15 * Math.abs(Math.log((sourceChars + 6) / (expectedSource + 6)))
        const countCost = Math.abs(take - expectedUnits) * 0.25
        const startSplit =
          i > 0 && unitBlockIds[i] === unitBlockIds[i - 1] ? 1.2 : 0
        const endSplit =
          i + take < unitCount && unitBlockIds[i + take - 1] === unitBlockIds[i + take]
            ? 1.2
            : 0
        const total = current + lengthCost + countCost + startSplit + endSplit
        if (total < dp[j + 1][i + take]) {
          dp[j + 1][i + take] = total
          action[j + 1][i + take] = { kind: 'pair', start: i }
        }
      }
    }
  }

  const pairs: BilingualParagraph[] = []
  const steps: Array<{ kind: 'pair' | 'skipBlock' | 'skipSource'; j: number; start: number; end: number }> = []
  let cursor = unitCount
  let blockCursor = blockCount
  while (cursor > 0 || blockCursor > 0) {
    const step = action[blockCursor][cursor]
    if (!step) break
    if (step.kind === 'skipSource') {
      steps.push({ kind: 'skipSource', j: blockCursor - 1, start: step.start, end: step.start + 1 })
      cursor = step.start
    } else if (step.kind === 'skipBlock') {
      steps.push({ kind: 'skipBlock', j: blockCursor - 1, start: step.start, end: step.start })
      blockCursor -= 1
    } else {
      steps.push({ kind: 'pair', j: blockCursor - 1, start: step.start, end: cursor })
      blockCursor -= 1
      cursor = step.start
    }
  }
  steps.reverse()
  let pendingSource: string[] = []
  for (const step of steps) {
    if (step.kind === 'skipSource') {
      pendingSource.push(sourceUnits[step.start])
      continue
    }
    if (step.kind === 'skipBlock') continue
    if (pendingSource.length) {
      pairs.push({ source: pendingSource.join(' '), translation: null })
      pendingSource = []
    }
    pairs.push({
      source: sourceUnits.slice(step.start, step.end).join(' '),
      translation: translationBlocks[step.j].trim() || null,
    })
  }
  if (pendingSource.length) {
    pairs.push({ source: pendingSource.join(' '), translation: null })
  }
  return pairs.length
    ? pairs
    : sourceBlocks.map(block => ({ source: block, translation: null }))
}

function headingNumberOf(text: string): string | null {
  const nested = text.match(/^(\d+(?:\.\d+)+)\.?\s+/)
  if (nested) return nested[1]
  const top = text.match(/^(\d+)\.\s+/)
  return top ? top[1] : null
}

function headingNumbersOf(blocks: string[]): Set<string> {
  const numbers = new Set<string>()
  for (const block of blocks) {
    const number = headingNumberOf(block)
    if (number) numbers.add(number)
  }
  return numbers
}

/**
 * Pair the English source and its Chinese translation paragraph by paragraph.
 * Translation sentences are matched in order to source paragraphs, so each
 * English paragraph is followed immediately by its Chinese counterpart.
 */
export function buildBilingualPages(
  source: string,
  translation: string,
  range?: [number, number] | null,
): BilingualPage[] {
  if (!source.trim() || !translation.trim()) return []
  const reflowed = reflowPdfText(source)
  const sourcePages = parsePageBlocks(reflowed)
  if (!sourcePages.size && !range) return []

  const allSourceBlocks = sourcePages.size
    ? [...sourcePages.values()].flat()
    : (parsePageBlocks(`[第 1 页]\n${reflowed}`).get(1) ?? [])
  const sourceHeadingNums = headingNumbersOf(cleanSourceBlocks(allSourceBlocks))
  const translationPages = fallbackTranslationPages(
    parseTranslationBlocks(translation),
    sourceHeadingNums,
  )
  if (!translationPages.size) return []

  if (range) {
    const [start, end] = range
    const rawSourceBlocks = sourcePages.size
      ? cleanSourceBlocks(
          [...sourcePages.entries()]
            .filter(([page]) => page >= start && page <= end)
            .sort(([a], [b]) => a - b)
            .flatMap(([, blocks]) => blocks),
        )
      : parsePageBlocks(`[第 1 页]\n${reflowed}`).get(1) ?? []
    const selected = [...translationPages.entries()]
      .filter(([page]) => page >= start && page <= end)
      .sort(([a], [b]) => a - b)
    const translationBlocks: string[] = []
    const translationBlockUnits: string[][] = []
    selected.forEach(([, data], pageIndex) => {
      data.blocks.forEach((block, blockIndex) => {
        const previous = translationBlocks[translationBlocks.length - 1]
        const units = data.blockUnits[blockIndex] ?? [block]
        const firstOfPage = pageIndex > 0 && blockIndex === 0
        const mergeAcrossPage =
          firstOfPage &&
          Boolean(previous) &&
          ((!endsSentence(previous!) &&
            !/^\d+[.\s、]/.test(block) &&
            !isShortLabel(previous!)) ||
            (/^\d+(?:\.\d+)*\.?\s*[\u4e00-\u9fff]/.test(previous!) &&
              previous!.length <= 160))
        if (mergeAcrossPage) {
          translationBlocks[translationBlocks.length - 1] = joinBlock([previous, block])
          const mergedText = translationBlocks[translationBlocks.length - 1]
          const mergedUnits = (mergedText.match(/[^。！？]+[。！？]*/g) ?? [])
            .map(sentence => sentence.trim())
            .filter(Boolean)
          translationBlockUnits[translationBlockUnits.length - 1] = mergedUnits.length
            ? mergedUnits
            : [mergedText]
          return
        }
        translationBlocks.push(block)
        translationBlockUnits.push(units)
      })
    })
    if (!rawSourceBlocks.length) return []
    const cleaned = rawSourceBlocks
    return [{
      page: start,
      endPage: end,
      source: cleaned,
      translation: translationBlocks,
      pairs: alignPairsToBlocks(cleaned, translationBlocks, translationBlockUnits),
    }]
  }

  return [...sourcePages.keys()]
    .sort((a, b) => a - b)
    .map(page => {
      const cleaned = cleanSourceBlocks(sourcePages.get(page) ?? [])
      const translated = translationPages.get(page)
      return {
        page,
        source: cleaned,
        translation: translated?.blocks ?? [],
        pairs: alignPairsToBlocks(cleaned, translated?.blocks ?? [], translated?.blockUnits ?? []),
      }
    })
}

function normalizeWhitespace(text: string): string {
  return text.replace(/\s+/g, ' ').trim()
}

/**
 * Attach each page-by-page translation pair to the last source block it covers.
 * The original content blocks stay untouched, so the lesson can render the
 * Chinese paragraph directly below the English paragraph it translates.
 */
export function attachTranslationsToBlocks(
  blocks: Array<{ page: number | null; text: string }>,
  source: string,
  translation: string,
  range?: [number, number] | null,
): Map<number, string[]> {
  const attached = new Map<number, string[]>()
  if (!translation.trim() || !source.trim()) return attached

  let pages = buildBilingualPages(source, translation, null)
  if (range) pages = pages.filter(page => page.page >= range[0] && page.page <= range[1])
  if (!pages.length && range) {
    const ranged = buildBilingualPages(source, translation, range)
    if (ranged.length) pages = ranged
  }
  if (!pages.length && translation.trim()) {
    const lastIndex = blocks.reduce((last, block, index) => (block.page === null && block.text.trim() ? index : last), -1)
    if (lastIndex >= 0) attached.set(lastIndex, [translation.trim()])
    return attached
  }

  const hasPageMarks = blocks.some(block => block.page !== null)
  const buckets = new Map<number, Array<{ index: number; text: string }>>()
  let currentPage: number | null = null
  blocks.forEach((block, index) => {
    if (block.page !== null) {
      currentPage = block.page
      return
    }
    const text = normalizeWhitespace(block.text)
    if (!text) return
    const bucket = hasPageMarks ? currentPage : (pages[0]?.page ?? 0)
    if (bucket == null) return
    if (!buckets.has(bucket)) buckets.set(bucket, [])
    buckets.get(bucket)!.push({ index, text })
  })

  for (const page of pages) {
    const items = buckets.get(page.page) ?? []
    if (!items.length) continue
    let full = ''
    const spans = items.map(item => {
      const start = full.length + (full ? 1 : 0)
      full += (full ? ' ' : '') + item.text
      return { index: item.index, start, end: full.length }
    })
    let cursor = 0
    for (const pair of page.pairs) {
      const pairSource = normalizeWhitespace(pair.source)
      if (!pairSource) continue
      let start = full.indexOf(pairSource, cursor)
      if (start < 0) start = full.indexOf(pairSource)
      if (start < 0) {
        // Cleaned source can occasionally normalize a separator differently;
        // fall back to a long prefix so the translation still lands nearby.
        const prefix = pairSource.slice(0, 80)
        start = prefix.length >= 24 ? full.indexOf(prefix, cursor) : -1
        if (start < 0) continue
      }
      const pairEnd = start + pairSource.length
      const zh = pair.translation?.trim()
      if (!zh) continue
      let target = spans.find(span => start < span.end && pairEnd <= span.end)
      if (!target) {
        target = [...spans].reverse().find(span => span.start < pairEnd && span.end > start)
      }
      if (!target) continue
      cursor = start + 1
      const covered = spans
        .map(span => ({
          span,
          overlap: Math.min(span.end, pairEnd) - Math.max(span.start, start),
        }))
        .filter(item => item.overlap > 0)
      const zhUnits = (zh.match(/[^。！？]+[。！？]*/g) ?? [])
        .map(unit => unit.trim())
        .filter(Boolean)
      if (covered.length <= 1 || zhUnits.length <= 1) {
        const existing = attached.get(target.index)
        if (existing) existing.push(zh)
        else attached.set(target.index, [zh])
        continue
      }
      const totalWeight = covered.reduce((sum, item) => sum + item.overlap, 0)
      let unitStart = 0
      let weightSoFar = 0
      covered.forEach((item, coveredIndex) => {
        weightSoFar += item.overlap
        const unitEnd =
          coveredIndex === covered.length - 1
            ? zhUnits.length
            : Math.max(unitStart, Math.round((weightSoFar / totalWeight) * zhUnits.length))
        if (unitEnd > unitStart) {
          const slice = zhUnits.slice(unitStart, unitEnd).join('')
          const existing = attached.get(item.span.index)
          if (existing) existing.push(slice)
          else attached.set(item.span.index, [slice])
        }
        unitStart = unitEnd
      })
      if (unitStart < zhUnits.length) {
        const existing = attached.get(target.index)
        const tail = zhUnits.slice(unitStart).join('')
        if (existing) existing.push(tail)
        else attached.set(target.index, [tail])
      }
    }
  }
  return attached
}
