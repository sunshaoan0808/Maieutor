import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { StudySession } from './StudySession'
import { TooltipProvider } from '../../ui'
import { setApiSessionUser } from '../../services/sessionScope'
import type { AnkiCardItem } from '../../services/ankiApi'

const card: AnkiCardItem = { id: 42, front: '极限的定义', back: 'ε-δ', source: 'manual', interval_days: 1, ease_factor: 2.5, repetitions: 1, last_quality: 4 }

let root: Root | null = null
let host: HTMLDivElement

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  localStorage.clear()
  setApiSessionUser(7)
  vi.stubGlobal('matchMedia', () => ({ matches: true }))
  host = document.createElement('div')
  document.body.appendChild(host)
})

afterEach(() => {
  act(() => root?.unmount())
  root = null
  host.remove()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  setApiSessionUser(null)
})

function renderSession(queue: AnkiCardItem[], props?: { onExit?: (n: number) => void; onReview?: (c: AnkiCardItem, q: number) => Promise<void> }) {
  act(() => {
    root = createRoot(host)
    root.render(
      <TooltipProvider>
        <StudySession queue={queue} onExit={props?.onExit ?? (() => {})} onReview={props?.onReview as never} />
      </TooltipProvider>,
    )
  })
}

async function reviewOnce(quality: number) {
  renderSession([card])
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: ' ' }))
  })
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: String(quality >= 4 ? 3 : 1) }))
    await new Promise(resolve => setTimeout(resolve, 10))
  })
  act(() => root?.unmount())
  root = null
}

it('reviews the same card again later as a new attempt', async () => {
  const fetch = vi.fn(async () => new Response(JSON.stringify(card), { headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetch)

  await reviewOnce(4)
  await reviewOnce(1)

  expect(fetch).toHaveBeenCalledTimes(2)
  const bodies = fetch.mock.calls.map(call => JSON.parse(String((call as unknown as [string, RequestInit])[1].body)))
  expect(bodies[0].quality).not.toBe(bodies[1].quality)
  expect(bodies[0].attempt_id).not.toBe(bodies[1].attempt_id)
})

it('unmounts answer initially, keeps question visible on expand, preserves toggle button DOM identity, and does not grade or reset attempt on collapse', async () => {
  const richCard: AnkiCardItem = {
    ...card,
    id: 101,
    front: '**什么是梯度下降？**\n\n$w_{t+1} = w_t - \\eta \\nabla L$',
    back: '沿负梯度方向迭代更新参数。\n\n![示意图](https://example.com/grad.png)\n\n| 变量 | 含义 |\n| --- | --- |\n| η | 学习率 |',
  }
  const fetch = vi.fn(async () => new Response(JSON.stringify(richCard), { headers: { 'Content-Type': 'application/json' } }))
  vi.stubGlobal('fetch', fetch)

  renderSession([richCard])

  // Card is not a clickable role="button" and does not have aria-live on the card itself.
  const article = host.querySelector('article')!
  expect(article).toBeTruthy()
  expect(article.getAttribute('role')).toBeNull()
  expect(article.getAttribute('aria-live')).toBeNull()
  expect(host.querySelector('[role="status"][aria-live="polite"]')).toBeTruthy()

  // Answer is not mounted initially (no hidden image preloaded, no table, no grades).
  expect(host.querySelector('img')).toBeNull()
  expect(host.querySelector('table')).toBeNull()
  expect(host.querySelector('[role="group"][aria-label="这张卡记得多少"]')).toBeNull()
  expect(article.querySelector('strong')?.textContent).toBe('什么是梯度下降？')
  expect(article.querySelector('.katex')).toBeTruthy()

  // Clicking on the card body does not flip it (allows text selection without mis-flips).
  await act(async () => {
    article.click()
  })
  expect(host.querySelector('img')).toBeNull()

  // Locate explicit toggle button and verify stable DOM identity across expand & collapse.
  const toggleBtn = host.querySelector<HTMLButtonElement>('button[aria-expanded]')!
  expect(toggleBtn).toBeTruthy()
  expect(toggleBtn.textContent?.trim()).toBe('显示答案')
  expect(toggleBtn.getAttribute('aria-expanded')).toBe('false')
  const controlsId = toggleBtn.getAttribute('aria-controls')!
  expect(controlsId).toBeTruthy()
  expect(document.getElementById(controlsId)).toBeNull()

  // Expand answer: same button DOM node, question remains visible, answer mounts.
  await act(async () => {
    toggleBtn.focus()
    toggleBtn.click()
  })
  expect(host.querySelector('button[aria-expanded]')).toBe(toggleBtn)
  expect(toggleBtn.textContent?.trim()).toBe('收起答案')
  expect(toggleBtn.getAttribute('aria-expanded')).toBe('true')
  expect(document.activeElement).toBe(toggleBtn)
  expect(document.getElementById(controlsId)).toBeTruthy()
  expect(article.querySelector('strong')?.textContent).toBe('什么是梯度下降？')
  expect(host.querySelector('img')?.getAttribute('src')).toBe('https://example.com/grad.png')
  expect(host.querySelector('table')).toBeTruthy()
  expect(host.querySelector('[role="group"][aria-label="这张卡记得多少"]')).toBeTruthy()

  // Collapse answer: same button DOM node, does not submit or advance, blocks number grading.
  await act(async () => {
    toggleBtn.click()
  })
  expect(host.querySelector('button[aria-expanded]')).toBe(toggleBtn)
  expect(toggleBtn.textContent?.trim()).toBe('显示答案')
  expect(toggleBtn.getAttribute('aria-expanded')).toBe('false')
  expect(document.getElementById(controlsId)).toBeNull()
  expect(fetch).not.toHaveBeenCalled()

  // Number keys while collapsed do nothing.
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '3', bubbles: true }))
  })
  expect(fetch).not.toHaveBeenCalled()

  // Re-expand and grade; verify attempt was created once and preserved cleanly.
  await act(async () => {
    toggleBtn.click()
  })
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '3', bubbles: true }))
    await new Promise(resolve => setTimeout(resolve, 10))
  })
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(host.textContent).toContain('这一轮做完了')
})

it('blocks number hotkeys inside code and visual blocks while allowing grading from normal answer prose', async () => {
  const codeAndVisualCard: AnkiCardItem = {
    ...card,
    id: 202,
    front: '看下面代码与图卡',
    back: '普通答案说明\n\n```ts\nconst answer = 42\n```\n\n```html\n<p>plain</p>\n```',
  }
  const onReview = vi.fn(async () => {})
  renderSession([codeAndVisualCard], { onReview })

  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }))
  })

  const codeCopyBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '复制')!
  const visualTabBtn = host.querySelector('button[role="tab"]')!
  expect(codeCopyBtn).toBeTruthy()
  expect(visualTabBtn).toBeTruthy()

  // Number keys inside code block or visual block must NOT trigger grading.
  await act(async () => {
    codeCopyBtn.dispatchEvent(new KeyboardEvent('keydown', { key: '3', bubbles: true, cancelable: true }))
    visualTabBtn.dispatchEvent(new KeyboardEvent('keydown', { key: '2', bubbles: true, cancelable: true }))
  })
  expect(onReview).not.toHaveBeenCalled()

  // Number key on normal answer paragraph DOES grade.
  const normalParagraph = [...host.querySelectorAll('p')].find(p => p.textContent?.includes('普通答案说明'))!
  expect(normalParagraph).toBeTruthy()
  await act(async () => {
    normalParagraph.dispatchEvent(new KeyboardEvent('keydown', { key: '3', bubbles: true, cancelable: true }))
    await new Promise(resolve => setTimeout(resolve, 10))
  })
  expect(onReview).toHaveBeenCalledOnce()
})

it('disables collapsing while saving, scrolls #mx-scroll on expand/advance, and hands off focus on card advance', async () => {
  const scrollHost = document.createElement('div')
  scrollHost.id = 'mx-scroll'
  const scrollTo = vi.fn()
  scrollHost.scrollTo = scrollTo
  scrollHost.scrollTop = 240
  scrollHost.getBoundingClientRect = () => ({ top: 60, bottom: 660, left: 0, right: 800, width: 800, height: 600, x: 0, y: 60, toJSON: () => ({}) })
  document.body.appendChild(scrollHost)
  scrollHost.appendChild(host)

  let resolveGrade!: () => void
  const onReview = vi.fn(() => new Promise<void>(done => { resolveGrade = done }))
  const cards: AnkiCardItem[] = [
    { ...card, id: 1, front: '第一题', back: '第一答' },
    { ...card, id: 2, front: '第二题', back: '第二答' },
  ]
  renderSession(cards, { onReview })

  // Mock heading below the visible viewport so expanding scrolls #mx-scroll smoothly (or auto under reduced motion).
  const toggleBtn = host.querySelector<HTMLButtonElement>('button[aria-expanded]')!
  const origProtoRect = HTMLElement.prototype.getBoundingClientRect
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    if (this === scrollHost) {
      return { top: 60, bottom: 660, left: 0, right: 800, width: 800, height: 600, x: 0, y: 60, toJSON: () => ({}) }
    }
    if (this.tagName === 'H3') {
      return { top: 720, bottom: 744, left: 0, right: 600, width: 600, height: 24, x: 0, y: 720, toJSON: () => ({}) }
    }
    if (this.tagName === 'ARTICLE') {
      return { top: -180, bottom: 500, left: 0, right: 600, width: 600, height: 680, x: 0, y: -180, toJSON: () => ({}) }
    }
    return origProtoRect.call(this)
  })

  await act(async () => {
    toggleBtn.click()
  })
  // Expanding a long question scrolls the answer heading into view.
  expect(scrollTo).toHaveBeenCalledWith({ top: 876, behavior: 'auto' })
  scrollTo.mockClear()

  // Trigger grading -> saving disables toggle button so user cannot collapse mid-save.
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '3', bubbles: true }))
  })
  expect(toggleBtn.disabled).toBe(true)
  await act(async () => {
    toggleBtn.click()
  })
  expect(toggleBtn.getAttribute('aria-expanded')).toBe('true')

  // Complete grading -> advances to card 2, resets collapsed, scrolls #mx-scroll to card top, focuses card top.
  await act(async () => {
    resolveGrade()
    await new Promise(resolve => setTimeout(resolve, 10))
  })
  expect(host.textContent).toContain('第二题')
  expect(host.textContent).not.toContain('第二答')
  expect(host.querySelector('button[aria-expanded]')?.getAttribute('aria-expanded')).toBe('false')
  expect(scrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'auto' })
  expect(document.activeElement?.getAttribute('aria-label')).toBe('题目')

  // Re-attach host to document.body before afterEach removes it.
  document.body.appendChild(host)
  scrollHost.remove()
})

it('没有语音引擎时不留朗读按钮', () => {
  // jsdom 默认没有 speechSynthesis：不能出现点了没反应的死按钮
  renderSession([card])
  expect(host.querySelector('[aria-label="朗读这张卡"]')).toBeNull()
  expect(host.querySelector('[aria-label="循环朗读"]')).toBeNull()
})

it('有语音引擎和音色时出现朗读与循环按钮', async () => {
  const speak = vi.fn()
  const synth = {
    getVoices: () => [{ lang: 'zh-CN', name: 'stub', default: true }],
    speak,
    cancel: vi.fn(),
    pause: vi.fn(),
    resume: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    speaking: false,
    pending: false,
    paused: false,
    onvoiceschanged: null,
  }
  class Utterance {
    text: string
    lang = ''
    rate = 1
    onboundary: null = null
    onend: null = null
    onerror: null = null
    constructor(text: string) { this.text = text }
  }
  Object.defineProperty(window, 'speechSynthesis', { value: synth, configurable: true })
  vi.stubGlobal('SpeechSynthesisUtterance', Utterance)
  try {
    renderSession([card])
    await act(async () => { await Promise.resolve() })
    const readBtn = host.querySelector('[aria-label="朗读这张卡"]') as HTMLButtonElement | null
    const loopBtn = host.querySelector('[aria-label="循环朗读"]') as HTMLButtonElement | null
    expect(readBtn).not.toBeNull()
    expect(loopBtn).not.toBeNull()
    expect(loopBtn?.getAttribute('aria-pressed')).toBe('false')
    await act(async () => { readBtn?.click() })
    expect(speak).toHaveBeenCalledTimes(1)
    expect(String(speak.mock.calls[0][0].text)).toContain('极限的定义')
    await act(async () => { loopBtn?.click() })
    expect(host.querySelector('[aria-label="关闭循环朗读"]')?.getAttribute('aria-pressed')).toBe('true')
  } finally {
    // 清掉 stub，避免影响后面的用例
    delete (window as unknown as Record<string, unknown>).speechSynthesis
  }
})
