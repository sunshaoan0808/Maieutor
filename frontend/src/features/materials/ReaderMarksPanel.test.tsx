import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ReaderMarksPanel, type MarksTab } from './ReaderMarksPanel'
import type { MaterialAnnotation, MaterialBookmark } from '../../services/readerStateApi'
import type { MaterialHighlight } from '../../services/highlightApi'

let root: Root
let host: HTMLDivElement

function bookmark(overrides: Partial<MaterialBookmark>): MaterialBookmark {
  return {
    id: 1,
    offset: 0,
    percent: 0,
    label: null,
    locator: null,
    created_at: '2026-12-11T00:00:00Z',
    ...overrides,
  }
}

function highlight(overrides: Partial<MaterialHighlight>): MaterialHighlight {
  return {
    id: 1,
    quote: '',
    start_offset: 0,
    end_offset: 0,
    color: 'amber',
    note: null,
    chapter_id: null,
    created_at: '2026-12-11T00:00:00Z',
    ...overrides,
  }
}

function annotation(overrides: Partial<MaterialAnnotation>): MaterialAnnotation {
  return {
    id: 1,
    quote: '',
    start_offset: 0,
    end_offset: 0,
    body: '',
    color: 'amber',
    created_at: '2026-12-11T00:00:00Z',
    updated_at: '2026-12-11T00:00:00Z',
    ...overrides,
  }
}

const callbacks = {
  onClose: vi.fn(),
  onJump: vi.fn(),
  onDeleteBookmark: vi.fn(),
  onDeleteHighlight: vi.fn(),
  onDeleteAnnotation: vi.fn(),
  onUpdateAnnotation: vi.fn(),
}

async function mount(props: {
  open?: boolean
  bookmarks?: MaterialBookmark[]
  highlights?: MaterialHighlight[]
  annotations?: MaterialAnnotation[]
  initialTab?: MarksTab
} = {}) {
  await act(async () =>
    root.render(
      <ReaderMarksPanel
        open={props.open ?? true}
        bookmarks={props.bookmarks ?? []}
        highlights={props.highlights ?? []}
        annotations={props.annotations ?? []}
        initialTab={props.initialTab}
        {...callbacks}
      />,
    ),
  )
}

function button(label: string): HTMLElement {
  const found = [...host.querySelectorAll('button')].find(
    el => el.textContent?.trim() === label || el.getAttribute('aria-label') === label,
  )
  expect(found, `button ${label}`).toBeTruthy()
  return found as HTMLElement
}

function rowButton(label: string): HTMLElement {
  const found = [...host.querySelectorAll('button')].find(el =>
    (el.textContent ?? '').replace(/\s+/g, ' ').includes(label),
  )
  expect(found, `row ${label}`).toBeTruthy()
  return found as HTMLElement
}

function tab(label: string): HTMLElement {
  const found = [...host.querySelectorAll('[role="tab"]')].find(el =>
    (el.textContent ?? '').trim().startsWith(label),
  )
  expect(found, `tab ${label}`).toBeTruthy()
  return found as HTMLElement
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  for (const fn of Object.values(callbacks)) fn.mockReset()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

it('renders nothing while closed and closes from the header', async () => {
  await mount({ open: false })
  expect(host.querySelector('[role="dialog"]')).toBeNull()

  await mount({ open: true })
  await act(async () => button('关闭标记').click())
  expect(callbacks.onClose).toHaveBeenCalledTimes(1)
})

it('shows the bookmark empty state and counts every tab', async () => {
  await mount({
    bookmarks: [bookmark({ id: 1, percent: 12, label: '第 1 章' })],
    highlights: [highlight({ id: 2, quote: '一句话', start_offset: 30 })],
    annotations: [annotation({ id: 3, body: '想法', quote: '引用' })],
  })

  expect(host.textContent).toContain('书签')
  expect(host.textContent).toContain('第 1 章')
  expect(host.textContent).toContain('标记')
  // Counts live in the tab strip, so each tab shows 1.
  expect(tab('高亮').textContent).toContain('1')
  expect(tab('批注').textContent).toContain('1')

  await mount({})
  expect(host.textContent).toContain('还没有书签，点工具栏书签按钮收藏当前位置')
  await act(async () => tab('高亮').click())
  expect(host.textContent).toContain('选中正文就能高亮')
  await act(async () => tab('批注').click())
  expect(host.textContent).toContain('选中正文 → 批注，写下你的想法')
})

it('jumps to a bookmark and deletes it', async () => {
  await mount({ bookmarks: [bookmark({ id: 7, offset: 420, percent: 21, label: null })] })

  await act(async () => rowButton('约 21%').click())
  expect(callbacks.onJump).toHaveBeenCalledWith(expect.objectContaining({ offset: 420 }))

  await act(async () => button('删除书签').click())
  expect(callbacks.onDeleteBookmark).toHaveBeenCalledWith(7)
})

it('lists highlights and jumps to their offset', async () => {
  await mount({ highlights: [highlight({ id: 9, quote: '选中的正文', start_offset: 88 })] })

  await act(async () => tab('高亮').click())
  await act(async () => rowButton('选中的正文').click())
  expect(callbacks.onJump).toHaveBeenCalledWith(expect.objectContaining({ offset: 88 }))

  await act(async () => button('删除高亮').click())
  expect(callbacks.onDeleteHighlight).toHaveBeenCalledWith(9)
})

it('passes the locator through so cross-view jumps keep their target', async () => {
  const locator = '{"v":1,"k":"epub","s":4}'
  await mount({ bookmarks: [bookmark({ id: 8, offset: -1, percent: 30, label: '第 5 节', locator })] })

  await act(async () => rowButton('第 5 节').click())
  expect(callbacks.onJump).toHaveBeenCalledWith({ offset: -1, locator })
})

it('edits an annotation body in place', async () => {
  await mount({ annotations: [annotation({ id: 11, body: '旧批注', quote: '原文' })] })

  await act(async () => tab('批注').click())
  expect(host.textContent).toContain('旧批注')

  await act(async () => button('编辑批注').click())
  const textarea = host.querySelector('textarea[aria-label="批注内容"]') as HTMLTextAreaElement
  expect(textarea).toBeTruthy()
  expect(textarea.value).toBe('旧批注')

  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setter.call(textarea, '新批注')
    textarea.dispatchEvent(new Event('input', { bubbles: true }))
  })

  await act(async () => button('保存批注').click())
  expect(callbacks.onUpdateAnnotation).toHaveBeenCalledWith(11, '新批注')
})

it('jumps to an annotation and deletes it', async () => {
  await mount({ annotations: [annotation({ id: 12, body: '想法', quote: '引用', start_offset: 55 })] })

  await act(async () => tab('批注').click())
  await act(async () => rowButton('想法').click())
  expect(callbacks.onJump).toHaveBeenCalledWith(expect.objectContaining({ offset: 55 }))

  await act(async () => button('删除批注').click())
  expect(callbacks.onDeleteAnnotation).toHaveBeenCalledWith(12)
})
