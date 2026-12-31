import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { HighlightLayer, scrollContainerToCharOffset } from './HighlightLayer'
import type { MaterialHighlight } from '../../services/highlightApi'

let root: Root
let host: HTMLDivElement
let container: HTMLDivElement

function highlight(overrides: Partial<MaterialHighlight>): MaterialHighlight {
  return {
    id: 1,
    quote: '',
    start_offset: 0,
    end_offset: 0,
    color: 'amber',
    note: null,
    chapter_id: null,
    created_at: '2026-11-01T00:00:00Z',
    ...overrides,
  }
}

async function mount(
  highlights: MaterialHighlight[],
  ref: { current: HTMLElement | null },
  onRemove = vi.fn(),
) {
  await act(async () => {
    root.render(<HighlightLayer containerRef={ref} highlights={highlights} onRemove={onRemove} />)
  })
  return onRemove
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  container = document.createElement('div')
  document.body.append(container)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  container.remove()
})

it('wraps matched quotes in marks and silently skips missing quotes', async () => {
  container.innerHTML = '<div data-material-prose-body="true"><p>第一段正文，第二段正文。</p></div>'
  const ref: { current: HTMLElement | null } = { current: container }
  const onRemove = await mount([
    highlight({ id: 1, quote: '第一段正文' }),
    highlight({ id: 2, quote: '不存在的文字' }),
  ], ref)

  const marks = container.querySelectorAll('mark[data-material-highlight-mark]')
  expect(marks).toHaveLength(1)
  expect(marks[0].textContent).toBe('第一段正文')
  expect(marks[0].getAttribute('data-highlight-id')).toBe('1')

  await act(async () => {
    ;(marks[0] as HTMLElement).click()
  })
  expect(onRemove).toHaveBeenCalledWith(1)
})

it('collapses whitespace while matching a saved quote', async () => {
  container.innerHTML = '<p data-material-prose-body="true">alpha\n   beta gamma</p>'
  const ref: { current: HTMLElement | null } = { current: container }
  await mount([highlight({ id: 3, quote: 'alpha beta' })], ref)

  const mark = container.querySelector('mark[data-material-highlight-mark]')
  expect(mark?.textContent?.replace(/\s+/g, ' ')).toBe('alpha beta')
})

it('marks each occurrence of repeated quotes and removes them on rerender', async () => {
  container.innerHTML = '<p data-material-prose-body="true">重复 重复</p>'
  const ref: { current: HTMLElement | null } = { current: container }
  await mount([
    highlight({ id: 4, quote: '重复' }),
    highlight({ id: 5, quote: '重复' }),
  ], ref)

  expect(container.querySelectorAll('mark[data-material-highlight-mark]')).toHaveLength(2)

  await act(async () => {
    root.render(<HighlightLayer containerRef={ref} highlights={[]} />)
  })
  expect(container.querySelectorAll('mark[data-material-highlight-mark]')).toHaveLength(0)
  expect(container.textContent).toContain('重复 重复')
})

it('scrolls to the measured character offset inside the prose body', () => {
  container.innerHTML =
    '<div data-material-prose-body="true"><p>封面</p><p>你好世界</p><p>结束</p></div>'
  container.getBoundingClientRect = () =>
    ({ top: 100, height: 1000, bottom: 1100, left: 0, right: 400, width: 400, x: 0, y: 100, toJSON: () => ({}) }) as DOMRect
  container.scrollTop = 30

  const setStart = vi.fn()
  const setEnd = vi.fn()
  const range = {
    setStart,
    setEnd,
    getBoundingClientRect: () =>
      ({ top: 500, height: 20, bottom: 520, left: 0, right: 100, width: 100, x: 0, y: 500, toJSON: () => ({}) }) as DOMRect,
  } as unknown as Range
  const createRange = vi.spyOn(document, 'createRange').mockReturnValue(range)

  expect(scrollContainerToCharOffset(container, 4)).toBe(true)
  const secondParagraphText = container.querySelectorAll('p')[1].firstChild
  expect(setStart).toHaveBeenCalledWith(secondParagraphText, 2)
  expect(setEnd).toHaveBeenCalledWith(secondParagraphText, 3)
  expect(container.scrollTop).toBe(270)
  createRange.mockRestore()
})

it('returns false without touching scrollTop when the offset or layout is unavailable', () => {
  container.innerHTML = '<p data-material-prose-body="true">短文本</p>'
  container.scrollTop = 40

  expect(scrollContainerToCharOffset(null, 0)).toBe(false)
  expect(scrollContainerToCharOffset(container, 99)).toBe(false)
  expect(scrollContainerToCharOffset(container, 1)).toBe(false)
  expect(container.scrollTop).toBe(40)
})
