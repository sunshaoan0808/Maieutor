import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useRecallHotkeys } from './useRecallHotkeys'

let host: HTMLDivElement
let root: Root
const onKey = vi.fn()
function Harness() {
  useRecallHotkeys(onKey)
  return (
    <>
      <button>button</button>
      <a href="#test">link</a>
      <input />
      <textarea />
      <select />
      <div contentEditable><span>editor</span></div>
      <div data-no-recall-hotkeys=""><button type="button" data-code-copy>copy</button><span>code</span></div>
      <p data-prose-text>normal answer paragraph</p>
    </>
  )
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  onKey.mockClear()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  act(() => root.render(<Harness />))
})
afterEach(() => { act(() => root.unmount()); host.remove() })
function key(target: EventTarget, init: KeyboardEventInit = {}) {
  const event = new KeyboardEvent('keydown', { key: '3', bubbles: true, cancelable: true, ...init })
  act(() => target.dispatchEvent(event))
  return event
}
it('ignores modifiers, repeat, composing, and already prevented events', () => {
  for (const init of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }, { repeat: true }, { isComposing: true }]) key(window, init)
  const event = new KeyboardEvent('keydown', { key: '3', cancelable: true })
  event.preventDefault()
  act(() => window.dispatchEvent(event))
  expect(onKey).not.toHaveBeenCalled()
  key(window)
  expect(onKey).toHaveBeenCalledOnce()
})
it('ignores inputs and nested editable elements, leaving native button/link activation intact', () => {
  for (const selector of ['input', 'textarea', 'select', '[contenteditable] span']) key(host.querySelector(selector)!)
  for (const selector of ['button', 'a']) for (const value of ['Enter', ' ']) {
    expect(key(host.querySelector(selector)!, { key: value }).defaultPrevented).toBe(false)
  }
  expect(onKey).not.toHaveBeenCalled()
})
it.each(['dialog', 'alertdialog', 'menu', 'listbox'])('does not penetrate an open %s even if focus has not moved yet', role => {
  const overlay = document.createElement('div')
  overlay.role = role
  host.append(overlay)
  key(window)
  expect(onKey).not.toHaveBeenCalled()
  overlay.remove()
  key(window)
  expect(onKey).toHaveBeenCalledOnce()
})
it('blocks recall hotkeys inside data-no-recall-hotkeys while allowing normal prose targets', () => {
  const copyBtn = host.querySelector('[data-code-copy]')!
  const codeText = host.querySelector('[data-no-recall-hotkeys] span')!
  for (const target of [copyBtn, codeText]) {
    for (const value of ['1', '2', '3', '4', ' ', 'Enter']) {
      key(target, { key: value })
    }
  }
  expect(onKey).not.toHaveBeenCalled()

  const prose = host.querySelector('[data-prose-text]')!
  key(prose, { key: '3' })
  key(prose, { key: ' ' })
  expect(onKey).toHaveBeenCalledTimes(2)
})
