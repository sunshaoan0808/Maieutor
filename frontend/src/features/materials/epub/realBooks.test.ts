/**
 * 真书验收（B5）。默认跳过，避免 CI 依赖本机样本：
 *
 *   EPUB_SAMPLES=/root/inbox/books/11.epub:/root/inbox/books/1342.epub npx vitest run src/features/materials/epub
 *
 * 只做「打得开 + 结构对 + 章节能渲染 + 全书至少有一节真正文」，
 * 观感（字号/间距/图片清晰度）靠人工，不在这里假装截图。
 */
import { readFileSync } from 'node:fs'
import { basename } from 'node:path'
import { describe, expect, it } from 'vitest'
import { flattenToc, openEpub } from './epubZip'

const samples = (process.env.EPUB_SAMPLES ?? '')
  .split(/[:,]/)
  .map((item) => item.trim())
  .filter(Boolean)

/** 首节常是封面/图版（无文字），所以抽查若干个而不是死盯第 0 节。 */
const MAX_PROBES = 14

describe.skipIf(samples.length === 0)('真书验收', () => {
  for (const path of samples) {
    it(`${basename(path)} 能打开并渲染章节`, async () => {
      const bytes = readFileSync(path)
      const buffer = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer
      const book = await openEpub(buffer)

      expect(book.sections.length).toBeGreaterThan(0)
      const toc = flattenToc(book.toc as never)
      const last = book.sections.length - 1
      const probes = [...new Set([0, Math.floor(last / 2), last, ...Array.from({ length: 9 }, (_, i) => i + 1)])]
        .filter((index) => index >= 0 && index <= last)
        .slice(0, MAX_PROBES)

      const lengths: number[] = []
      let images = 0
      for (const index of probes) {
        const doc = await book.sections[index].createDocument()
        expect(doc.body, `第 ${index + 1} 节没有 body`).toBeTruthy()
        lengths.push((doc.body.textContent ?? '').trim().length)
        images += doc.querySelectorAll('img, svg, image').length
      }

      const prose = lengths.filter((length) => length > 0)
      // 扫描版 EPUB 正文全是图片（无文字层），这类书要求至少渲染出图片
      expect(prose.length > 0 || images > 0, `抽查 ${probes.length} 节既无正文也无图片`).toBe(true)

      console.log(
        `[真书] ${basename(path)} ${(buffer.byteLength / 1024).toFixed(0)}KB · ${book.sections.length} 节 · TOC ${toc.length} 项 · 抽查 ${probes.length} 节中 ${prose.length} 节有正文 · 图片 ${images} · 最长 ${Math.max(...lengths)} 字`,
      )
    })
  }
})
