import { describe, expect, it } from 'vitest'
import { buildBilingualPages } from './MaterialTranslationPanel'
import { attachTranslationsToBlocks } from './bilingualPages'

describe('buildBilingualPages', () => {
  it('pairs English source and Chinese translation by page marker', () => {
    const source = '[第 1 页]\nThe first page discusses solder joints.\n\n[第 2 页]\nThe second page lists the results.'
    const translation =
      '## 第 1 小节（P.1-2）\n\n[第 1 页]\n1\n\n第一页讨论焊点。\n\n[第 2 页]\n2\n\n第二页列出结果。'
    const pages = buildBilingualPages(source, translation)
    expect(pages.map(page => page.page)).toEqual([1, 2])
    expect(pages[0].source.join(' ')).toContain('The first page discusses solder joints.')
    expect(pages[0].translation).toEqual(['第一页讨论焊点。'])
    expect(pages[1].translation).toEqual(['第二页列出结果。'])
  })

  it('keeps source pages that lack a translation', () => {
    const source = '[第 1 页]\nFirst page text.\n\n[第 2 页]\nSecond page text.'
    const translation = '[第 1 页]\n\n第一页译文。'
    const pages = buildBilingualPages(source, translation)
    expect(pages[0].translation).toEqual(['第一页译文。'])
    expect(pages[1].translation).toEqual([])
  })

  it('returns empty when the translation has no page markers', () => {
    expect(buildBilingualPages('[第 1 页]\nSome text.', '整篇中文译文')).toEqual([])
  })

  it('pairs a chapter range whose source lost its page markers', () => {
    const source = 'First paragraph about the method.\n\nSecond paragraph about the results.'
    const translation =
      '[第 4 页]\n\n第四页译文。\n\n[第 5 页]\n\n第五页译文。\n\n[第 6 页]\n\n第六页译文。'
    const pages = buildBilingualPages(source, translation, [4, 5])
    expect(pages).toHaveLength(1)
    expect(pages[0].page).toBe(4)
    expect(pages[0].endPage).toBe(5)
    expect(pages[0].translation).toEqual(['第四页译文。', '第五页译文。'])
  })

  it('attaches translations back to the original content block', () => {
    const blocks = [
      { page: 1, text: '' },
      { page: null, text: 'The first page discusses solder joints.' },
      { page: null, text: 'The second page lists the results.' },
    ]
    const source = '[第 1 页]\nThe first page discusses solder joints.\n\nThe second page lists the results.'
    const translation = '[第 1 页]\n\n第一页讨论焊点。\n\n第二页列出结果。'
    const attached = attachTranslationsToBlocks(blocks, source, translation, [1, 1])
    expect(attached.get(1)).toEqual(['第一页讨论焊点。'])
    expect(attached.get(2)).toEqual(['第二页列出结果。'])
  })
})
