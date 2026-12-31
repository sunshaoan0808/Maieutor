const MODEL_BOX_TAGS = 'box|callout|tip|card|note|summary-box|highlight-box'
const BLOCK_TAG_RE = new RegExp(
  `<(${MODEL_BOX_TAGS})(?:\\s+[^>]*)?>([\\s\\S]*?)</\\1>`,
  'gi',
)
const STRAY_TAG_RE = new RegExp(`</?(?:${MODEL_BOX_TAGS})(?:\\s+[^>]*)?>`, 'gi')

function formatAsBlockquote(inner: string): string {
  const lines = inner
    .replace(/^\r?\n+|\r?\n+$/g, '')
    .split(/\r?\n/)
    .map(line => line.replace(/^[ \t]+/, ''))
    .filter((line, idx, arr) => line !== '' || (idx > 0 && idx < arr.length - 1))
  if (lines.length === 0) return ''
  return '\n\n' + lines.map(line => (line ? `> ${line}` : '>')).join('\n') + '\n\n'
}

const PANDOC_HEADING_ATTR_RE = /^(#{1,6}[ \t]+[^\r\n]+?)[ \t]+\{(?:[#.][^}\r\n]+|-)\}[ \t]*$/gm
const BARE_BRACKET_LOCAL_IMAGE_RE = /!?\[(\/api\/(?:materials|uploads)\/[^\]\s()]+?\.(?:png|jpe?g|gif|webp|svg)(?:\?[^\]\s()]*)?)\](?!\()/gi
const DISPLAY_LATEX_BRACKET_RE = /\\\[([\s\S]+?)\\\]/g
const INLINE_LATEX_PAREN_RE = /\\\(([^\r\n]+?)\\\)/g

/**
 * Converts standard LaTeX delimiters `\(...\)` and `\[...\]` into remark-math
 * `$...$` / `$$...$$` safely outside fenced code blocks and inline code spans.
 */
export function normalizeMathDelimiters(raw: string): string {
  if (!raw || (!raw.includes('\\(') && !raw.includes('\\['))) return raw
  const fenceSegments = raw.split(/(```[\s\S]*?```|~~~[\s\S]*?~~~)/g)
  return fenceSegments
    .map((seg, idx) => {
      if (idx % 2 === 1) return seg
      if (!seg.includes('\\(') && !seg.includes('\\[')) return seg
      // Split by inline code spans (`...` or ``...``) so code examples stay untouched
      const inlineSegments = seg.split(/(`+[^`\r\n]+?`+)/g)
      return inlineSegments
        .map((part, pIdx) => {
          if (pIdx % 2 === 1) return part
          let out = part.replace(DISPLAY_LATEX_BRACKET_RE, (_m, inner: string) => {
            const trimmed = inner.trim()
            return trimmed ? `\n\n$$\n${trimmed}\n$$\n\n` : _m
          })
          out = out.replace(INLINE_LATEX_PAREN_RE, (_m, inner: string) => {
            const trimmed = inner.trim()
            return trimmed ? `$${trimmed}$` : _m
          })
          return out
        })
        .join('')
    })
    .join('')
}

/**
 * Preserves user-uploaded Markdown verbatim while only normalizing `\(...\)` / `\[...\]`
 * LaTeX delimiters so KaTeX renders all standard math formats without altering prose.
 */
export function normalizeUserMarkdown(raw: string): string {
  if (!raw) return raw
  return normalizeMathDelimiters(raw)
}

/**
 * Cleans non-standard model wrapper tags (e.g. `<box>...</box>` or stray `</box>`)
 * and Pandoc/Quarto heading attributes (e.g. `{.unnumbered}`, `{#sec-intro}`)
 * and normalizes `\(...\)` / `\[...\]` LaTeX delimiters outside code blocks,
 * without altering real HTML/XML code examples.
 */
export function normalizeModelMarkdown(raw: string): string {
  if (!raw) return raw
  const withMath = normalizeMathDelimiters(raw)
  const segments = withMath.split(/(```[\s\S]*?```|~~~[\s\S]*?~~~)/g)
  return segments
    .map((seg, i) => {
      if (i % 2 === 1) return seg
      let out = seg.replace(PANDOC_HEADING_ATTR_RE, '$1')
      if (out.includes('/api/')) {
        out = out.replace(BARE_BRACKET_LOCAL_IMAGE_RE, (_m, url: string) => `![原图](${url})`)
      }
      if (out.includes('<')) {
        out = out.replace(BLOCK_TAG_RE, (_m, _tag, inner: string) => formatAsBlockquote(inner))
        // Strip stray unclosed/orphan tags and de-indent lines immediately preceding an orphan closing tag
        out = out.replace(
          new RegExp(`((?:^[ \\t]{4,}[^\\r\\n]+\\r?\\n)+)[ \\t]*</(?:${MODEL_BOX_TAGS})>[ \\t]*`, 'gim'),
          (_m, indented: string) => formatAsBlockquote(indented),
        )
        out = out.replace(STRAY_TAG_RE, '')
      }
      return out
    })
    .join('')
}
