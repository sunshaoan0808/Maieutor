import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Prose, splitStreamingMarkdown } from './Prose'
import { readChatBlockDragData } from '../lib/chatBlockDrag'
import { toast } from './toast'
import { normalizeModelMarkdown } from './proseSanitize'
import {
  extractVisualMarkdownBlocks,
  hasVisualMarkdownBlocks,
  replaceMindmapBlockInMarkdown,
  sliceMarkdownSafely,
} from '../lib/markdownVisuals'

describe('normalizeModelMarkdown', () => {
  it('converts indented <box>...</box> wrappers into clean blockquotes without leaking tags', () => {
    const src = [
      '采用主动回忆复习。',
      '',
      '<box>',
      '    比如尝试解释：为什么 LangGraph 执行到 END，不一定代表用户任务完成？',
      '</box>',
    ].join('\n')
    const out = normalizeModelMarkdown(src)
    expect(out).not.toContain('</box>')
    expect(out).not.toContain('<box>')
    expect(out).toContain('> 比如尝试解释：为什么 LangGraph 执行到 END，不一定代表用户任务完成？')
  })

  it('cleans orphan indented lines followed by a stray </box> closing tag', () => {
    const src = '    忘记的卡片重新学习，能够独立解释的卡片适当延长复习间隔。\n</box>'
    const out = normalizeModelMarkdown(src)
    expect(out).not.toContain('</box>')
    expect(out).toContain('> 忘记的卡片重新学习，能够独立解释的卡片适当延长复习间隔。')
  })

  it('preserves <box> tags inside fenced code blocks', () => {
    const src = '```xml\n<box>demo</box>\n```'
    expect(normalizeModelMarkdown(src)).toBe(src)
  })

  it('strips Pandoc heading attributes like {.unnumbered} outside code blocks', () => {
    const src = '## 本书的使命 {.unnumbered}\n\n```md\n## 保留 {.unnumbered}\n```'
    const out = normalizeModelMarkdown(src)
    expect(out).toContain('## 本书的使命\n')
    expect(out).toContain('## 保留 {.unnumbered}')
  })
})

describe('Prose rendering fixes', () => {
  it('drags only the table header, copying the complete source without neighboring paragraphs', () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    const host = document.createElement('div')
    const root = createRoot(host)
    const table = '| 日期 | 内容 |\n| --- | --- |\n| 第一天 | **复习** |'
    const text = `介绍\n\n${table}\n\n结尾`
    act(() => root.render(<Prose>{text}</Prose>))
    const head = host.querySelector('thead')!
    expect(head.draggable).toBe(true)
    expect(host.querySelector('tbody')!.closest('[draggable="true"]')).toBeNull()
    expect(host.textContent).not.toContain('移入笔记')
    const data = new Map<string, string>()
    const transfer = { setData: data.set.bind(data), getData: data.get.bind(data) } as unknown as DataTransfer
    head.dispatchEvent(Object.assign(new Event('dragstart', { bubbles: true }), { dataTransfer: transfer }))
    expect(readChatBlockDragData(transfer)).toMatchObject({ kind: 'table', markdown: table })
    head.dispatchEvent(new Event('dragend', { bubbles: true }))
    act(() => root.render(<Prose streaming>{text}</Prose>))
    expect(host.querySelector('thead')!.draggable).toBe(false)
    act(() => root.unmount())
  })
  it('opens a bound retest in the same app window with its exact evaluation and retest ids', () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    const host = document.createElement('div')
    const root = createRoot(host)
    function Target() {
      return <span>{useLocation().search}</span>
    }
    act(() => root.render(<MemoryRouter><Routes>
      <Route path="/" element={<Prose>{'[开始独立复测](/practice/22?evaluation=3&retest_id=5) [教材](https://example.org/)'}</Prose>} />
      <Route path="/practice/:id" element={<Target />} />
    </Routes></MemoryRouter>))
    const [retest, external] = host.querySelectorAll('a')
    expect(external.target).toBe('_blank')
    expect(retest.target).not.toBe('_blank')
    act(() => retest.click())
    expect(host.textContent).toBe('?evaluation=3&retest_id=5')
    act(() => root.unmount())
  })

  it('renders CJK bold spans adjacent to closing punctuation and rewrites relative image paths', () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    act(() => {
      root.render(
        <Prose resolveImageSrc={src => `/api/materials/9/assets/${src}`}>
          {'**马尔可夫决策过程（Markov Decision Process, MDP）**用状态描述问题。\n\n![图8-2](images/fig8-2.svg)'}
        </Prose>,
      )
    })
    const strong = host.querySelector('strong')
    expect(strong?.textContent).toBe('马尔可夫决策过程（Markov Decision Process, MDP）')
    expect(host.textContent).not.toContain('**')
    const img = host.querySelector('img')
    expect(img?.getAttribute('src')).toBe('/api/materials/9/assets/images/fig8-2.svg')
    act(() => root.unmount())
    host.remove()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('resets the 1400ms copy timer on rapid clicks and clears it on unmount', async () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    vi.useFakeTimers()
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })
    const clearSpy = vi.spyOn(window, 'clearTimeout')
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    act(() => {
      root.render(<Prose>{'```ts\nconst x = 1\n```'}</Prose>)
    })
    const btn = host.querySelector('button')!
    await act(async () => {
      btn.click()
      await Promise.resolve()
    })
    expect(btn.textContent).toBe('已复制')

    act(() => {
      vi.advanceTimersByTime(1000)
    })
    await act(async () => {
      btn.click()
      await Promise.resolve()
    })
    // Timer was reset, so 600ms later (1600ms from first click) it should still show copied.
    act(() => {
      vi.advanceTimersByTime(600)
    })
    expect(btn.textContent).toBe('已复制')

    act(() => root.unmount())
    expect(clearSpy).toHaveBeenCalled()
    host.remove()
  })

  it('shows an error toast when clipboard copy fails', async () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    const writeText = vi.fn().mockRejectedValue(new Error('denied'))
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })
    const errSpy = vi.spyOn(toast, 'error')
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    act(() => {
      root.render(<Prose>{'```ts\nconst y = 2\n```'}</Prose>)
    })
    const btn = host.querySelector('button')!
    await act(async () => {
      btn.click()
      await Promise.resolve()
    })
    expect(errSpy).toHaveBeenCalledWith('复制失败，请手动选中代码复制')
    act(() => root.unmount())
    host.remove()
  })

  it('marks code block interactive container with data-no-recall-hotkeys without tagging plain prose', () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    act(() => {
      root.render(<Prose>{'普通答案段落\n\n```ts\nconst z = 3\n```'}</Prose>)
    })
    const paragraph = host.querySelector('p')!
    const copyBtn = host.querySelector('button')!
    expect(paragraph.closest('[data-no-recall-hotkeys]')).toBeNull()
    expect(copyBtn.closest('[data-no-recall-hotkeys]')).not.toBeNull()
    act(() => root.unmount())
    host.remove()
  })

  it('normalizes bare bracketed local material image paths into real img tags', () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    act(() => {
      root.render(<Prose>{'见下图：\n\n[/api/materials/96/assets/images/02/fig2-4.png]'}</Prose>)
    })
    const img = host.querySelector('img')
    expect(img).not.toBeNull()
    expect(img?.getAttribute('src')).toBe('/api/materials/96/assets/images/02/fig2-4.png')
    act(() => root.unmount())
    host.remove()
  })

  it('renders GitHub-style callouts, document variant, and Mermaid mindmap inside Prose', () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    const md = [
      '> [!NOTE]',
      '> 这是注记正文。',
      '',
      '> [!WARNING] 易错提醒',
      '> 不要忽略缓存失效边界。',
      '',
      '```mindmap',
      'mindmap',
      '  root((注意力机制))',
      '    Query Key Value',
      '```',
    ].join('\n')
    act(() => {
      root.render(<Prose variant="document">{md}</Prose>)
    })
    expect(host.querySelector('[data-variant="document"]')).not.toBeNull()
    const noteAside = host.querySelector('aside[data-callout="note"]')
    const warnAside = host.querySelector('aside[data-callout="warning"]')
    expect(noteAside?.textContent).toContain('注记')
    expect(noteAside?.textContent).toContain('这是注记正文')
    expect(warnAside?.textContent).toContain('易错提醒')
    expect(warnAside?.textContent).toContain('不要忽略缓存失效边界')
    expect(host.textContent).not.toContain('[!NOTE]')
    expect(host.textContent).not.toContain('[!WARNING]')
    expect(host.textContent).toContain('注意力机制')
    expect(host.textContent).toContain('Query Key Value')
    act(() => root.unmount())
    host.remove()
  })
})

describe('markdownVisuals helpers', () => {
  it('extracts and replaces exact mindmap blocks without corrupting surrounding markdown', () => {
    const doc = [
      '# 笔记',
      '',
      '```mindmap',
      'mindmap',
      '  root((第一章))',
      '    旧节点',
      '```',
      '',
      '结尾段落',
    ].join('\n')
    expect(hasVisualMarkdownBlocks(doc)).toBe(true)
    const blocks = extractVisualMarkdownBlocks(doc)
    expect(blocks).toHaveLength(1)
    expect(blocks[0].lang).toBe('mindmap')

    const next = replaceMindmapBlockInMarkdown(doc, 'mindmap\n  root((第一章))\n    新节点', blocks[0].code)
    expect(next).toContain('新节点')
    expect(next).not.toContain('旧节点')
    expect(next).toContain('# 笔记')
    expect(next).toContain('结尾段落')
  })

  it('slices long markdown safely without breaking an open Mermaid fence', () => {
    const longDoc = `${'段落内容\n'.repeat(30)}\`\`\`mermaid\nmindmap\n  root((安全截断))\n    子节点\n\`\`\`\n后续正文`
    const fenceStart = longDoc.indexOf('```mermaid')
    const sliced = sliceMarkdownSafely(longDoc, fenceStart + 18)
    expect(sliced).toContain('root((安全截断))')
    expect(sliced).toContain('子节点')
    expect(sliced.endsWith('```')).toBe(true)
  })
})

describe('splitStreamingMarkdown', () => {
  it('memoizes completed top-level blocks and keeps open fences or trailing text in active', () => {
    const p1 = '第一段详细说明：'.repeat(18)
    const code = '```ts\nconst x = 1\nconst y = 2\n```'
    const openFence = '```python\ndef running():\n    return 42'
    const doc = `${p1}\n\n${code}\n\n${openFence}`
    const { stable, active } = splitStreamingMarkdown(doc)
    expect(stable).toHaveLength(2)
    expect(stable[0]).toBe(p1)
    expect(stable[1]).toBe(code)
    expect(active).toBe(openFence)
  })
})

describe('LaTeX delimiter normalization and user Markdown fidelity', () => {
  it('renders inline \\(...\\) and block \\[...\\] formulas via KaTeX without touching code spans', async () => {
    const sample = [
      '如果苹果价格是 \\(a\\)，梨是 \\(b\\)，就写成 \\(a>b\\)。',
      '',
      '- \\(a\\ge b\\)：\\(a\\) 大于或等于 \\(b\\)',
      '- \\(a\\le b\\)：\\(a\\) 小于或等于 \\(b\\)',
      '',
      '简单记：“不超过、至多”用 \\(\\le\\)；“至少、不少于”用 \\(\\ge\\)。代码里的 `\\(a\\ge b\\)` 原样保留。',
      '',
      '\\[a^2 + b^2 \\ge 2ab\\]',
    ].join('\n')

    const box = document.createElement('div')
    document.body.appendChild(box)
    const root = createRoot(box)
    try {
      await act(async () => {
        root.render(<Prose>{sample}</Prose>)
      })
      const katexNodes = box.querySelectorAll('.katex')
      expect(katexNodes.length).toBeGreaterThanOrEqual(8)
      // Raw unrendered TeX commands must NOT leak into prose text outside code spans
      const codeText = box.querySelector('code')?.textContent
      expect(codeText).toBe('\\(a\\ge b\\)')
      const nonCodeText = Array.from(box.querySelectorAll('p, li'))
        .map(el => el.textContent ?? '')
        .join(' ')
      expect(nonCodeText).not.toContain('(a\\ge b)')
      expect(nonCodeText).not.toContain('(\\le)')
    } finally {
      await act(async () => {
        root.unmount()
      })
      box.remove()
    }
  })
})
