import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Prose } from './Prose'
import { toast } from './toast'
import { normalizeModelMarkdown } from './proseSanitize'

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
