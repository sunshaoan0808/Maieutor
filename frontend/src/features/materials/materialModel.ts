import type { MaterialDocRole, MaterialItem } from '../../services/materialApi'
import { formatNumber } from '../../lib/dates'
import { getLocale, tr } from '../../i18n'
import type { RetrievalProjectionStatus } from '../../services/aiSettingsApi'
import { parsePdfBlocks } from './pdfBlocks'

/*
 * View model for the materials library: file kinds, retrieval readiness,
 * outline extraction from the stored text, and upload validation that
 * mirrors the backend's rules so the learner hears "why" before uploading.
 */

export const TEXT_EXT = [
  '.md', '.markdown', '.html', '.htm', '.txt',
  '.csv', '.tsv', '.json', '.jsonl', '.yaml', '.yml', '.xml',
  '.rst', '.tex', '.log', '.ini', '.toml', '.rtf',
  '.ipynb', '.cfg', '.conf', '.properties', '.env',
  '.py', '.js', '.ts', '.tsx', '.jsx', '.vue', '.svelte',
  '.java', '.kt', '.swift', '.scala', '.rb', '.php',
  '.c', '.cpp', '.h', '.hpp', '.go', '.rs', '.r', '.m',
  '.sql', '.css', '.scss', '.less', '.sh', '.zsh', '.bat', '.ps1',
  '.proto', '.graphql', '.prisma',
] as const
export const IMAGE_EXT = ['.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg'] as const
export const ACCEPTED_EXT = ['.pdf', '.docx', '.pptx', '.epub', ...TEXT_EXT, ...IMAGE_EXT] as const
export const ARCHIVE_EXT = ['.zip'] as const
export const ACCEPT_ATTR = ACCEPTED_EXT.join(',')
export const ACCEPT_UPLOAD_ATTR = [...ACCEPTED_EXT, ...ARCHIVE_EXT].join(',')
export const MAX_UPLOAD_MB = 200
export const MAX_IMAGE_UPLOAD_MB = 50

export function isImageFile(file: Pick<File, 'name'>): boolean {
  const lower = file.name.toLowerCase()
  const ext = lower.includes('.') ? lower.slice(lower.lastIndexOf('.')) : ''
  return (IMAGE_EXT as readonly string[]).includes(ext)
}

export function isArchiveFile(file: Pick<File, 'name'>): boolean {
  return file.name.toLowerCase().endsWith('.zip')
}

export function checkArchiveUpload(file: Pick<File, 'name' | 'size'>): UploadCheck {
  if (!isArchiveFile(file)) return { ok: false, reason: `「${file.name}」不是 .zip 压缩包。` }
  if (file.size === 0) return { ok: false, reason: `「${file.name}」是空文件。` }
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) return { ok: false, reason: `「${file.name}」超过 ${MAX_UPLOAD_MB} MB。` }
  return { ok: true }
}

export type FileKind = 'pdf' | 'docx' | 'pptx' | 'epub' | 'md' | 'html' | 'txt' | 'image' | 'other'

export const KIND_META: Record<FileKind, { label: string; short: string }> = {
  pdf: { label: 'PDF 文档', short: 'PDF' },
  docx: { label: 'Word 文档', short: 'DOCX' },
  pptx: { label: 'PPT 演示文稿', short: 'PPT' },
  epub: { label: 'EPUB 电子书', short: 'EPUB' },
  md: { label: 'Markdown', short: 'MD' },
  html: { label: 'HTML 网页', short: 'HTML' },
  txt: { label: '纯文本', short: 'TXT' },
  image: { label: '图片', short: 'IMG' },
  other: { label: '其他', short: 'FILE' },
}

export function kindOf(m: Pick<MaterialItem, 'file_type' | 'title'>): FileKind {
  const raw = (m.file_type || m.title.split('.').pop() || '').toLowerCase().replace(/^\./, '')
  if (raw === 'pdf' || raw === 'docx' || raw === 'pptx' || raw === 'epub' || raw === 'md' || raw === 'html' || raw === 'txt') return raw
  if (raw === 'markdown') return 'md'
  if (raw === 'htm') return 'html'
  if (raw === 'png' || raw === 'jpg' || raw === 'jpeg' || raw === 'gif' || raw === 'webp' || raw === 'svg') return 'image'
  return 'other'
}

/** Title without the file extension the upload used as its name. */
export function displayTitle(title: string): string {
  return title.replace(/\.(pdf|docx|pptx|epub|md|markdown|html|htm|txt|png|jpe?g|gif|webp|svg)$/i, '')
}

export interface IndexingProgress {
  done: number
  total: number
  percent: number | null
}

export interface Readiness {
  key: 'ready' | 'keyword' | 'indexing' | 'failed' | 'extract_failed' | 'none'
  label: string
  detail: string
  tone: 'success' | 'neutral' | 'ink' | 'warning' | 'danger'
  canRetry: boolean
  progress?: IndexingProgress
}

/**
 * How well the coach can use this material. Extraction failure comes first:
 * without text nothing downstream can work, and retrying the index won't help.
 */
function readinessBaseOf(
  m: Pick<MaterialItem, 'content_status' | 'retrieval_projection'> & Partial<Pick<MaterialItem, 'file_type' | 'title'>>,
  semanticAvailable = true,
): Readiness {
  if (m.content_status === 'image' || (m.file_type && kindOf({ file_type: m.file_type, title: m.title ?? '' }) === 'image')) {
    return {
      key: 'none',
      label: '图片资料',
      detail: '已保存到资料库，可直接预览原图，并支持 Markdown 文档中的图片链接引用。',
      tone: 'neutral',
      canRetry: false,
    }
  }
  if (m.content_status === 'failed') {
    return {
      key: 'extract_failed',
      label: '没能读出文字',
      detail: '这份文件里没有可提取的文字，可能是扫描件或图片。换一份可复制文字的版本再上传。',
      tone: 'danger',
      canRetry: false,
    }
  }
  const p: RetrievalProjectionStatus | null | undefined = m.retrieval_projection
  if (!p) {
    return { key: 'none', label: '可用于对话', detail: '教练会在对话里按标题和内容引用这份资料。', tone: 'neutral', canRetry: false }
  }
  switch (p.status) {
    case 'ready':
      return {
        key: 'ready',
        label: '已建立语义索引',
        detail: `${p.vector_chunk_count || p.chunk_count} 个片段可按意思检索，教练能引用到具体段落。`,
        tone: 'success',
        canRetry: false,
      }
    case 'indexing':
    case 'pending': {
      const total = Math.max(0, Number(p.chunk_count || 0))
      const done = Math.max(0, Number(p.vector_chunk_count || 0))
      const percent = total > 0 && done > 0 ? Math.min(99, Math.round((done / total) * 100)) : null
      if (percent !== null) {
        return {
          key: 'indexing',
          label: `正在建立索引 ${percent}%`,
          detail: `已向量化 ${done} / ${total} 段，不影响直接阅读原文。`,
          tone: 'ink',
          canRetry: false,
          progress: { done, total, percent },
        }
      }
      if (p.status === 'indexing' && total > 0) {
        return {
          key: 'indexing',
          label: '正在建立索引',
          detail: `共 ${total} 段，后台向量化中，不影响直接阅读原文。`,
          tone: 'ink',
          canRetry: false,
          progress: { done: 0, total, percent: null },
        }
      }
      return {
        key: 'indexing',
        label: '正在建立索引',
        detail: '已在后台排队建索引，可直接阅读原文，完成前教练先用关键词检索。',
        tone: 'ink',
        canRetry: false,
        progress: { done: 0, total, percent: null },
      }
    }
    case 'failed':
      return {
        key: 'failed',
        label: '索引失败',
        detail: p.last_error ? `原因：${p.last_error}` : '语义索引没有建好，现在只能按关键词检索。可以重试。',
        tone: 'warning',
        canRetry: true,
      }
    case 'degraded':
      return {
        key: 'keyword',
        label: '关键词检索',
        detail: semanticAvailable
          ? `已保存 ${p.chunk_count} 个文本片段，暂时按关键词检索。可以重试建立语义索引。`
          : `已保存 ${p.chunk_count} 个文本片段，按关键词检索。在设置里配置向量模型后，可以按意思检索。`,
        tone: 'neutral',
        canRetry: semanticAvailable,
      }
    default:
      return { key: 'keyword', label: '关键词检索', detail: '这份资料按关键词检索。', tone: 'neutral', canRetry: false }
  }
}

/** 「解析质检」一句话：手机端只想知道这份资料读得准不准。 */
function qualityOf(
  m: Partial<Pick<MaterialItem, 'extraction_report'>>,
): { label: string; detail: string; tone: Readiness['tone']; verdict: string } | null {
  const report = m.extraction_report
  const ratio = report?.text?.rare_ratio
  if (!report || ratio == null) return null
  const verdict = String(report.verdict || 'ok')
  const accent = Math.max(0, 100 - ratio * 100).toFixed(2)
  const repaired = report.repair?.applied && report.repair?.total ? `，已自动修正 ${report.repair.total} 处` : ''
  if (verdict === 'ocr_recommended') {
    return {
      label: '文字层不可靠',
      detail: `文字层缺失或图像页过多${repaired}，建议 OCR 兜底。`,
      tone: 'warning',
      verdict,
    }
  }
  if (verdict === 'needs_review') {
    return {
      label: '解析需复核',
      detail: `错字率 ${(ratio * 100).toFixed(2)}%${repaired}，需要定向校正。`,
      tone: 'warning',
      verdict,
    }
  }
  return {
    label: '已建立语义索引',
    detail: `文本准确率 ${accent}%${repaired}。`,
    tone: 'success',
    verdict,
  }
}

/**
 * 阅读可用性 + 解析质检。质检只在「有报告且需要人看」时改写标签/语气，
 * 正文准确率正常时只把准确率补进说明，不额外增加界面元素。
 */
export function readinessOf(
  m: Pick<MaterialItem, 'content_status' | 'retrieval_projection'> &
    Partial<Pick<MaterialItem, 'file_type' | 'title' | 'extraction_report'>>,
  semanticAvailable = true,
): Readiness {
  const base = readinessBaseOf(m, semanticAvailable)
  const quality = qualityOf(m)
  if (!quality) return base
  const detail = `${base.detail} ${quality.detail}`.trim()
  if (quality.verdict === 'needs_review' || quality.verdict === 'ocr_recommended') {
    return {
      ...base,
      label: base.key === 'ready' ? quality.label : base.label,
      detail,
      tone: base.tone === 'danger' ? base.tone : quality.tone,
    }
  }
  return { ...base, detail }
}

/* ---------------- Outline ---------------- */

export interface OutlineEntry {
  level: number
  text: string
  line: number
  /** Character offset of this line's start in the source content. */
  offset: number
  /**
   * 0-based index among rendered Markdown headings (h1-h4), or null when the
   * entry comes from a plain-text "第X章/部分" line that does not render as a
   * DOM heading element.
   */
  headingIndex: number | null
  /** Stable id for plain-text numbered headings (PDF); Markdown headings keep using headingIndex. */
  id?: string
}

function pdfLineOf(content: string, offset: number, state: { line: number; pos: number }): number {
  while (state.pos < offset) {
    if (content.charCodeAt(state.pos) === 10) state.line += 1
    state.pos += 1
  }
  return state.line
}

/** Markdown-style headings, "第X章" lines, and plain-text numbered PDF headings as a reading outline. */
export function outlineOf(content: string | null | undefined, max = 200): OutlineEntry[] {
  if (!content || max <= 0) return []
  type Draft = Omit<OutlineEntry, 'id'> & { fromPdf?: boolean }
  const out: Draft[] = []
  const fenced = new Set<number>()
  let inFence = false
  let headingCount = 0
  let lineIndex = 0
  let pos = 0

  while (pos <= content.length) {
    const nl = content.indexOf('\n', pos)
    const end = nl === -1 ? content.length : nl
    const raw = end > pos && content[end - 1] === '\r' ? content.slice(pos, end - 1) : content.slice(pos, end)
    const lineStart = pos

    if (/^\s*```/.test(raw)) {
      fenced.add(lineStart)
      inFence = !inFence
    } else if (inFence) {
      fenced.add(lineStart)
    } else {
      const md = /^ {0,3}(#{1,4})\s+(.+?)\s*#*\s*$/.exec(raw)
      if (md) {
        const cleanHeading = md[2].replace(/\s+\{[#.][^}\r\n]+\}\s*$/, '').trim()
        if (cleanHeading) {
          out.push({
            level: md[1].length,
            text: cleanHeading,
            line: lineIndex,
            offset: lineStart,
            headingIndex: headingCount,
          })
          headingCount += 1
        }
      } else {
        const chapter = /^\s*(第[一二三四五六七八九十百零\d]+(?:[章节篇]|部分))\s*[:：、.\s]?\s*(.{0,40})$/.exec(raw)
        if (chapter) {
          out.push({
            level: 2,
            text: `${chapter[1]}${chapter[2] ? ` ${chapter[2].trim()}` : ''}`,
            line: lineIndex,
            offset: lineStart,
            headingIndex: null,
          })
        }
      }
    }

    if (nl === -1) break
    pos = nl + 1
    lineIndex += 1
  }

  const seenTitles = new Set<string>()
  const seenLines = new Set(out.map(entry => entry.offset))
  const lineState = { line: 0, pos: 0 }
  const pdfHeads = parsePdfBlocks(content).filter(block => block.kind === 'heading')
  // PDF 书眉（版面页边重复的「1.2 表面组装技术（1）」）和插图题注不是正文结构，别进目录。
  const runningHeaderBase = new Set<string>()
  const headerCount = new Map<string, number>()
  for (const block of pdfHeads) {
    const m = /^(.*?)\s*[（(]\s*\d{1,3}\s*[)）]\s*$/.exec(block.text)
    if (!m) continue
    const base = m[1].trim()
    headerCount.set(base, (headerCount.get(base) ?? 0) + 1)
  }
  for (const [base, count] of headerCount) if (count >= 2) runningHeaderBase.add(base)
  for (const block of pdfHeads) {
    if (/^图\s*\d{1,3}\s*[-–—]\s*\d{1,3}/.test(block.text)) continue
    // 扉页目录行（「1.3 … /6」）只是章节名+页码，正文里有同名真标题，不进目录。
    if (/\s*\/\s*\d{1,3}\s*$/.test(block.text)) continue
    const headerBase = /^(.*?)\s*[（(]\s*\d{1,3}\s*[)）]\s*$/.exec(block.text)?.[1]?.trim()
    if (headerBase && runningHeaderBase.has(headerBase)) continue
    // 目录只收「第N章」和「N.N 小节」两级；正文里的「2．…」「1）…」枚举项是段落编号，不进目录。
    const chapterHead = /^第?\s*[一二三四五六七八九十百零\d]{1,3}\s*(?:章|篇|部分)[\s　]?/.test(block.text)
    const sectionHead = /^\d{1,2}\.\d{1,2}(?!\d)[\s　]/.test(block.text)
    if (!chapterHead && !sectionHead) continue
    // 版面上小节名常被追页号「3.1　钢网的设计（6）」；显示和去重都按去掉页号后的名字。
    const title = block.text.replace(/\s*[（(]\s*\d{1,3}\s*[)）]\s*$/, '').trim()
    // 表格/参数行（「65.8 425 ℃ 87.7」）长得像小节号，靠“必须有中文标题”挡掉。
    if (!/[\u4e00-\u9fff]{2,}/.test(title)) continue
    const titleKey = title.replace(/[\s　]+/g, '')
    if (seenTitles.has(titleKey)) continue
    seenTitles.add(titleKey)
    const line = pdfLineOf(content, block.offset, lineState)
    const lineStart = content.lastIndexOf('\n', block.offset - 1) + 1
    if (seenLines.has(lineStart) || fenced.has(lineStart)) continue
    seenLines.add(lineStart)
    out.push({
      level: chapterHead ? 1 : 2,
      text: title,
      line,
      offset: block.offset,
      headingIndex: null,
      fromPdf: true,
    })
  }

  out.sort((a, b) => a.offset - b.offset || a.line - b.line)
  return out.slice(0, max).map((draft, index) => {
    const { fromPdf, ...entry } = draft
    return fromPdf ? { ...entry, id: headingId(entry.text, index) } : entry
  })
}

/** Stable id for a heading so the outline can scroll to it. */
export function headingId(text: string, index: number): string {
  return `h-${index}-${text.replace(/\s+/g, '-').replace(/[^\p{L}\p{N}-]/gu, '').slice(0, 32)}`
}

/* ---------------- Text stats ---------------- */

/** Characters of CJK + words of Latin text, a fair "length" for mixed notes. */
export function textLength(content: string | null | undefined): number {
  if (!content) return 0
  const cjk = content.match(/[㐀-鿿豈-﫿]/g)?.length ?? 0
  const latinWords = content.replace(/[㐀-鿿豈-﫿]/g, ' ').match(/[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*/g)?.length ?? 0
  return cjk + latinWords
}

/** Reading minutes at ~400 CJK chars / 200 Latin words per minute. */
export function readingMinutes(content: string | null | undefined): number {
  if (!content) return 0
  const cjk = content.match(/[㐀-鿿豈-﫿]/g)?.length ?? 0
  const latin = content.replace(/[㐀-鿿豈-﫿]/g, ' ').match(/[A-Za-z0-9]+/g)?.length ?? 0
  return Math.max(1, Math.round(cjk / 400 + latin / 200))
}

export function formatCount(n: number): string {
  if (n >= 10_000) {
    if (getLocale() === 'en-US') return new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(n)
    return `${(n / 10_000).toFixed(n >= 100_000 ? 0 : 1)} 万`
  }
  return formatNumber(n)
}

/* ---------------- Upload validation ---------------- */

export interface UploadCheck {
  ok: boolean
  reason?: string
}

export function checkUpload(file: Pick<File, 'name' | 'size'>): UploadCheck {
  const lower = file.name.toLowerCase()
  const ext = lower.includes('.') ? lower.slice(lower.lastIndexOf('.')) : ''
  if (!(ACCEPTED_EXT as readonly string[]).includes(ext)) {
    const hint = ext === '.doc'
      ? '旧版 .doc 请另存为 .docx 再上传。'
      : '支持 PDF、Word（.docx）、PPT（.pptx）、EPUB、Markdown、TXT、HTML、常见代码文件及 PNG/JPG/GIF/WebP/SVG 图片。'
    return { ok: false, reason: `「${file.name}」的格式不支持。${hint}` }
  }
  if (file.size === 0) return { ok: false, reason: `「${file.name}」是空文件。` }
  const maxMb = (IMAGE_EXT as readonly string[]).includes(ext) ? MAX_IMAGE_UPLOAD_MB : MAX_UPLOAD_MB
  if (file.size > maxMb * 1024 * 1024) return { ok: false, reason: `「${file.name}」超过 ${maxMb} MB。` }
  return { ok: true }
}

/* ---------------- Filtering & ordering ---------------- */

export type SortKey = 'recent' | 'title'

export function filterMaterials(
  items: MaterialItem[],
  opts: { query: string; kind: FileKind | 'all'; projectId: number | 'all' | 'none' },
): MaterialItem[] {
  const q = opts.query.trim().toLowerCase()
  return items.filter(m => {
    if (opts.kind !== 'all' && kindOf(m) !== opts.kind) return false
    const projects = m.project_ids ?? []
    if (opts.projectId === 'none' && projects.length > 0) return false
    if (typeof opts.projectId === 'number' && !projects.includes(opts.projectId)) return false
    return !q || m.title.toLowerCase().includes(q)
  })
}

export function sortMaterials(items: MaterialItem[], sort: SortKey): MaterialItem[] {
  const list = items.slice()
  if (sort === 'title') list.sort((a, b) => displayTitle(a.title).localeCompare(displayTitle(b.title), 'zh-CN') || b.id - a.id)
  else list.sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : b.id - a.id))
  return list
}

/** Highlight query terms inside a search snippet. */
export function splitHighlight(text: string, query: string): Array<{ text: string; hit: boolean }> {
  const terms = query
    .trim()
    .split(/\s+/)
    .filter(t => t.length > 0)
    .map(t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  if (terms.length === 0) return [{ text, hit: false }]
  // split() with one capture group puts the matches at odd indices.
  const re = new RegExp(`(${terms.join('|')})`, 'i')
  return text
    .split(new RegExp(re.source, 'gi'))
    .map((part, i) => ({ text: part, hit: i % 2 === 1 }))
    .filter(part => part.text.length > 0)
}

/* ---------------- Display helpers ---------------- */

function plainSnippet(text: string): string {
  return text
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/[*_`>]+/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

/** A snippet that opens just before the first query term, markdown noise removed. */
export function snippetAround(text: string, query: string, before = 24, after = 150): string {
  const flat = plainSnippet(text)
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const lower = flat.toLowerCase()
  const hits = terms.map(t => lower.indexOf(t)).filter(i => i >= 0)
  const at = hits.length ? Math.min(...hits) : 0
  const start = Math.max(0, at - before)
  const end = Math.min(flat.length, at + after)
  return `${start > 0 ? '…' : ''}${flat.slice(start, end)}${end < flat.length ? '…' : ''}`
}

const norm = (s: string) => s.replace(/[\s:：·\-—_.,，。《》「」"'“”]/g, '').toLowerCase()

/** Drop a leading "# Title" that only repeats the material's own title. */
export function stripLeadingTitle(content: string, title: string): string {
  const m = /^\s*#\s+(.+?)\s*\r?\n/.exec(content)
  if (!m) return content
  const heading = norm(m[1])
  const own = norm(displayTitle(title))
  if (!heading || !own) return content
  const same = heading === own || (own.includes(heading) && heading.length / own.length > 0.5)
  return same ? content.slice(m[0].length).replace(/^\s*\n/, '') : content
}

/* ---------------- Document Role ---------------- */

export const DOC_ROLE_OPTIONS: ReadonlyArray<{ value: MaterialDocRole; label: string }> = [
  { value: 'textbook', label: '教材' },
  { value: 'notes', label: '笔记' },
  { value: 'exam', label: '试卷' },
  { value: 'reference', label: '参考' },
]

export function normalizeDocRole(role?: string | null): MaterialDocRole {
  if (role === 'notes' || role === 'exam' || role === 'reference' || role === 'textbook') {
    return role
  }
  return 'textbook'
}

export function docRoleLabel(role?: string | null): string {
  switch (normalizeDocRole(role)) {
    case 'notes':
      return tr('笔记')
    case 'exam':
      return tr('试卷')
    case 'reference':
      return tr('参考')
    default:
      return tr('教材')
  }
}
