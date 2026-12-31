/**
 * In-document search helpers for the PDF viewer.
 *
 * pdf.js hands back one text item per glyph run, so the raw page text arrives as
 * "机器 学习 是 什么" style fragments; collapse the whitespace before matching so
 * a reader typing a real phrase still finds it.
 */

export interface PdfSearchHit {
  page: number
  snippet: string
}

/** Stop scanning a document once this many hits are found. */
export const SEARCH_HIT_LIMIT = 200

/** Characters of context kept on each side of a hit. */
const SNIPPET_PADDING = 24

export function normalizeSearchText(value: string): string {
  return value.replace(/\s+/g, ' ').trim()
}

/**
 * All matches of `query` on one page, with a short context snippet each.
 * `query` is expected to be already normalised; matching is case-insensitive.
 */
export function matchPage(
  text: string,
  page: number,
  query: string,
  limit = SEARCH_HIT_LIMIT,
): PdfSearchHit[] {
  const needle = normalizeSearchText(query).toLowerCase()
  if (!text || needle.length < 2 || limit <= 0) return []
  const haystack = text.toLowerCase()
  const hits: PdfSearchHit[] = []
  let from = haystack.indexOf(needle)
  while (from >= 0 && hits.length < limit) {
    const start = Math.max(0, from - SNIPPET_PADDING)
    const end = Math.min(text.length, from + needle.length + SNIPPET_PADDING)
    hits.push({
      page,
      snippet: `${start > 0 ? '…' : ''}${text.slice(start, end)}${end < text.length ? '…' : ''}`,
    })
    from = haystack.indexOf(needle, from + needle.length)
  }
  return hits
}
