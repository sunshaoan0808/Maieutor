export type PdfBlockKind = 'heading' | 'para' | 'page' | 'figure'
export interface PdfBlock {
  kind: PdfBlockKind
  text: string
  offset: number
  pageNo: number | null
  level: number
  numbered: boolean
}

const PAGE_MARK = /^\[\s*第\s*(\d+)\s*页\s*\]$/
const PAGE_HEADING = /^#{1,6}\s*第\s*(\d+)\s*页$/
const FIGURE_LINE = /^!\[[^\]]*\]\([^)]*\)$/
const SENTENCE_END = /[。！？；：]$/
const CHAPTER = /^第\s*[0-9一二三四五六七八九十百零]+\s*(?:[章节篇]|部分)/
const CN_TOP = /^[一二三四五六七八九十百零]{1,3}\s*[、．.]/
const ARABIC_TOP = /^\d{1,2}\s*[．.](?!\d)/
const DOTTED = /^(\d{1,3}(?:[.．]\d{1,3}){1,3})/
const ARABIC_SUB = /^\d{1,2}\s*[）)]/
const CN_SUB = /^（\s*\d{1,2}\s*）/
const FIGURE_CAPTION = /^图\s*\d{1,3}\s*[-–—]\s*\d{1,3}/

/** 折行标题碎片：PDF 文本层被硬切成 2–6 字的短行，如「焊膏的 / 性能 / 评价」。 */
const SHARD_MAX = 8
const isShardLine = (line: string): boolean =>
  line.length > 0 &&
  line.length <= SHARD_MAX &&
  !SENTENCE_END.test(line) &&
  !PAGE_MARK.test(line) &&
  !FIGURE_CAPTION.test(line) &&
  !/^[\d（(]/.test(line)

const MD_HEADING = /^(#{1,6})\s+/
const TABLE_DELIMITER = /^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$/
const DISPLAY_MATH = /\$\$[\s\S]*?\$\$/
const INLINE_MATH = /(?:^|[^\\])\$(?!\d)(?:[^$\\\r\n]|\\.)+\$(?!\d)/

function isTableDelimiter(line: string): boolean {
  return line.includes('|') && TABLE_DELIMITER.test(line)
}

export function isPdfTableRow(line: string): boolean {
  return line.includes('|')
}

export function isPdfTableDelimiter(line: string): boolean {
  return isTableDelimiter(line)
}

/** 仅把含表格/公式/强调的 PDF 段落交给 Markdown 渲染，纯文本段落保持轻量 <p>。 */
export function pdfBlockNeedsRichText(text: string): boolean {
  return (
    DISPLAY_MATH.test(text) ||
    INLINE_MATH.test(text) ||
    /\*\*[^*\n]+\*\*/.test(text) ||
    text.split('\n').some((line, index, lines) => index > 0 && isTableDelimiter(line) && lines[index - 1].includes('|'))
  )
}

/** 段首标签（如「[表格 1]」）紧贴表格时补空行，避免 GFM 把表头并入标签段落。 */
export function pdfBlockMarkdown(text: string): string {
  const lines = text.split('\n')
  const out: string[] = []
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index]
    if (index > 0 && isTableDelimiter(line) && lines[index - 1].includes('|')) {
      const header = out.pop()
      if (header !== undefined) {
        if (out.length > 0 && out[out.length - 1].trim() !== '') out.push('')
        out.push(header)
      }
    }
    out.push(line)
  }
  return out.join('\n')
}

function headingLevel(line: string): number | null {
  if (!line) return null
  const md = MD_HEADING.exec(line)
  if (md) return Math.min(md[1].length - 1, 2)
  if (line.length > 40) return null
  if (SENTENCE_END.test(line)) return null
  if (FIGURE_CAPTION.test(line)) return 2
  const dotted = DOTTED.exec(line)
  if (dotted) {
    const segments = dotted[1].split(/[.．]/).length
    return Math.min(segments - 1, 2)
  }
  if (CN_SUB.test(line) || ARABIC_SUB.test(line)) return 1
  if (CHAPTER.test(line) || CN_TOP.test(line) || ARABIC_TOP.test(line)) return 0
  return null
}

/** 版心外的书眉：「1.2 表面组装技术（12）」只换页码，同一基名重复出现即视为页眉。 */
export function runningHeaderBase(text: string): string | null {
  const m = /^(.*?)\s*[（(]\s*\d{1,3}\s*[)）]\s*$/.exec(text)
  return m ? m[1].trim() : null
}

/** 本页正文里反复出现的书眉基名集合（≥2 次才算页眉，避免误伤真标题）。 */
export function pdfRunningHeaderBases(blocks: PdfBlock[]): Set<string> {
  const counts = new Map<string, number>()
  for (const block of blocks) {
    if (block.kind !== 'heading') continue
    const base = runningHeaderBase(block.text)
    if (base) counts.set(base, (counts.get(base) ?? 0) + 1)
  }
  return new Set([...counts].filter(([, count]) => count >= 2).map(([base]) => base))
}

export function parsePdfBlocks(content: string): PdfBlock[] {
  if (!content) return []

  const blocks: PdfBlock[] = []
  let pageNo: number | null = null
  let para: string[] = []
  let paraOffset = 0
  let paraPage: number | null = null
  // 尚未定性的折行碎片，遇到正文长行时升格为标题，否则回落进段落
  let shards: string[] = []
  let shardOffset = 0
  let mathFence = false

  const flush = () => {
    if (shards.length > 0) {
      if (para.length === 0) {
        paraOffset = shardOffset
        paraPage = pageNo
      }
      para.push(...shards)
      shards = []
    }
    if (para.length === 0) return
    blocks.push({
      kind: 'para',
      text: para.join('\n').trim(),
      offset: paraOffset,
      pageNo: paraPage,
      level: 0,
      numbered: false,
    })
    para = []
  }

  let pos = 0
  while (pos <= content.length) {
    const nl = content.indexOf('\n', pos)
    const end = nl === -1 ? content.length : nl
    const raw = end > pos && content[end - 1] === '\r' ? content.slice(pos, end - 1) : content.slice(pos, end)
    const lineStart = pos
    const text = raw.trim()

    if (!text) {
      flush()
    } else if (mathFence || text.startsWith('$$')) {
      // 展示公式块整体保留给 Markdown 渲染，不能被标题/折行碎片规则拆散。
      if (!mathFence) {
        flush()
        mathFence = true
        paraOffset = lineStart + (raw.length - raw.trimStart().length)
        paraPage = pageNo
      }
      para.push(text)
      if (text.endsWith('$$') && (text !== '$$' || para.length > 1)) {
        flush()
        mathFence = false
      }
    } else {
      const pageMark = PAGE_MARK.exec(text)
      const pageHeading = pageMark ? null : PAGE_HEADING.exec(text)
      if (pageMark || pageHeading) {
        flush()
        const n = Number((pageMark ?? pageHeading)![1])
        pageNo = n
        blocks.push({
          kind: 'page',
          text: pageMark ? text : `[第 ${n} 页]`,
          offset: lineStart + (raw.length - raw.trimStart().length),
          pageNo: n,
          level: 0,
          numbered: false,
        })
      } else if (FIGURE_LINE.test(text)) {
        flush()
        blocks.push({
          kind: 'figure',
          text,
          offset: lineStart + (raw.length - raw.trimStart().length),
          pageNo,
          level: 0,
          numbered: false,
        })
      } else {
        const level = headingLevel(text)
        if (level !== null) {
          flush()
          blocks.push({
            kind: 'heading',
            text: text.replace(MD_HEADING, ''),
            offset: lineStart + (raw.length - raw.trimStart().length),
            pageNo,
            level,
            numbered: !MD_HEADING.test(text),
          })
        } else if (isShardLine(text)) {
          if (shards.length === 0) shardOffset = lineStart + (raw.length - raw.trimStart().length)
          shards.push(text)
        } else {
          if (shards.length > 0) {
            const joined = shards.join('')
            // 碎片紧接正文长行、且自身不成句 → 判为被折行的无编号标题
            if (para.length === 0 && joined.length <= 24 && text.length >= 12) {
              blocks.push({
                kind: 'heading',
                text: joined,
                offset: shardOffset,
                pageNo,
                level: 2,
                numbered: false,
              })
              shards = []
            } else {
              if (para.length === 0) {
                paraOffset = shardOffset
                paraPage = pageNo
              }
              para.push(...shards)
              shards = []
            }
          }
          if (para.length === 0) {
            paraOffset = lineStart + (raw.length - raw.trimStart().length)
            paraPage = pageNo
          }
          para.push(text)
        }
      }
    }

    if (nl === -1) break
    pos = nl + 1
  }
  flush()

  return blocks
}
