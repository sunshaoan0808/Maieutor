import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { SelectionPopover, type SelectionTarget } from './SelectionPopover'

let host: HTMLDivElement
let root: Root

const sampleTarget: SelectionTarget = {
  text: '大阶段一（需求定义、底层数据契约）写得非常完整且逻辑闭环',
  term: '大阶段一（需求定义、底层数据契约）写得非常完整且逻辑闭环',
  top: 48,
  left: 220,
  placement: 'top',
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

it('renders 评论 · 问教练球 · 添加到笔记 and dispatches each action cleanly', async () => {
  const onComment = vi.fn()
  const onSideAsk = vi.fn()
  const onAddToNote = vi.fn()
  const onDismiss = vi.fn()

  await act(async () => {
    root.render(
      <SelectionPopover
        target={sampleTarget}
        onComment={onComment}
        onSideAsk={onSideAsk}
        onAddToNote={onAddToNote}
        onDismiss={onDismiss}
      />,
    )
  })

  const popover = document.body.querySelector<HTMLElement>('[data-side-pick-popover]')!
  expect(popover).not.toBeNull()
  expect(host.contains(popover)).toBe(false)

  const buttons = [...popover.querySelectorAll<HTMLButtonElement>('button')]
  expect(buttons.map(b => b.textContent?.trim())).toEqual(['评论', '问教练球', '添加到笔记'])

  // Hovering/focusing middle action hides both adjacent hairline dividers
  await act(async () => {
    buttons[1].focus()
  })
  const dividers = [...popover.querySelectorAll('i')]
  expect(dividers).toHaveLength(2)
  expect(dividers.every(d => d.getAttribute('data-hidden') === 'true')).toBe(true)

  // Clicking each action invokes its callback with selected text and dismisses
  await act(async () => { buttons[0].click() })
  expect(onComment).toHaveBeenCalledWith(sampleTarget.term, sampleTarget.text)

  await act(async () => { buttons[1].click() })
  expect(onSideAsk).toHaveBeenCalledWith(sampleTarget.term, sampleTarget.text)

  await act(async () => { buttons[2].click() })
  expect(onAddToNote).toHaveBeenCalledWith(sampleTarget.text)
  expect(onDismiss).toHaveBeenCalledTimes(3)
})

it('dismisses smoothly on Escape key, scroll, and resize', async () => {
  const onDismiss = vi.fn()
  await act(async () => {
    root.render(
      <SelectionPopover
        target={sampleTarget}
        onComment={vi.fn()}
        onDismiss={onDismiss}
      />,
    )
  })
  await act(async () => {
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
  })
  expect(onDismiss).toHaveBeenCalledTimes(1)

  const scroller = document.createElement('div')
  document.body.appendChild(scroller)
  try {
    await act(async () => {
      scroller.dispatchEvent(new Event('scroll'))
    })
    expect(onDismiss).toHaveBeenCalledTimes(2)
  } finally {
    scroller.remove()
  }

  await act(async () => {
    window.dispatchEvent(new Event('resize'))
  })
  expect(onDismiss).toHaveBeenCalledTimes(3)
})

it('clamps portaled fixed position to viewport width using measured popover width', async () => {
  const prevWidth = window.innerWidth
  const prevHeight = window.innerHeight
  Object.assign(window, { innerWidth: 375, innerHeight: 667 })
  const rectSpy = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    if (this.hasAttribute('data-side-pick-popover')) {
      return {
        x: 0, y: 0, width: 320, height: 40,
        top: 0, left: 0, right: 320, bottom: 40,
        toJSON: () => ({}),
      } as DOMRect
    }
    return {
      x: 0, y: 0, width: 0, height: 0,
      top: 0, left: 0, right: 0, bottom: 0,
      toJSON: () => ({}),
    } as DOMRect
  })

  try {
    await act(async () => {
      root.render(
        <SelectionPopover
          target={{ ...sampleTarget, left: 10, top: 2 }}
          onComment={vi.fn()}
          onSideAsk={vi.fn()}
          onAddToNote={vi.fn()}
          onDismiss={vi.fn()}
        />,
      )
    })
    const popover = document.body.querySelector<HTMLElement>('[data-side-pick-popover]')!
    // halfWidth (160) + margin (8) = 168px
    expect(popover.style.left).toBe('168px')
    expect(popover.style.top).toBe('8px')

    await act(async () => {
      root.render(
        <SelectionPopover
          target={{ ...sampleTarget, left: 370, top: 660 }}
          onComment={vi.fn()}
          onSideAsk={vi.fn()}
          onAddToNote={vi.fn()}
          onDismiss={vi.fn()}
        />,
      )
    })
    // vw (375) - halfWidth (160) - margin (8) = 207px; vh (667) - height (40) - margin (8) = 619px
    expect(popover.style.left).toBe('207px')
    expect(popover.style.top).toBe('619px')
  } finally {
    rectSpy.mockRestore()
    Object.assign(window, { innerWidth: prevWidth, innerHeight: prevHeight })
  }
})

it('renders material-reader actions 问教练 · 问教练球 · 搜资料 · 添加到笔记 and invokes callbacks', async () => {
  const onAskCoach = vi.fn()
  const onSideAsk = vi.fn()
  const onSearch = vi.fn()
  const onAddToNote = vi.fn()
  const onDismiss = vi.fn()

  await act(async () => {
    root.render(
      <SelectionPopover
        target={sampleTarget}
        onAskCoach={onAskCoach}
        onSideAsk={onSideAsk}
        onSearch={onSearch}
        onAddToNote={onAddToNote}
        onDismiss={onDismiss}
      />,
    )
  })

  const popover = document.body.querySelector<HTMLElement>('[data-side-pick-popover]')!
  const buttons = [...popover.querySelectorAll<HTMLButtonElement>('button')]
  expect(buttons.map(b => b.textContent?.trim())).toEqual(['问教练', '问教练球', '搜资料', '添加到笔记'])

  await act(async () => { buttons[0].click() })
  expect(onAskCoach).toHaveBeenCalledWith(sampleTarget.term, sampleTarget.text)

  await act(async () => { buttons[2].click() })
  expect(onSearch).toHaveBeenCalledWith(sampleTarget.text)
})
