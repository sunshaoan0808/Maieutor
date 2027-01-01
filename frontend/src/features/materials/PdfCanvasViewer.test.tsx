import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const pdf = vi.hoisted(() => ({
  getDocument: vi.fn(),
  getPage: vi.fn(),
  render: vi.fn(),
  destroy: vi.fn(),
  textRender: vi.fn(),
}))
vi.mock('pdfjs-dist', () => ({
  GlobalWorkerOptions: {},
  getDocument: pdf.getDocument,
  TextLayer: class {
    render = pdf.textRender
    cancel = vi.fn()
  },
}))
vi.mock('../../services/sessionScope', () => ({
  captureApiSession: () => ({ userId: 1, signal: new AbortController().signal }),
}))
import { PdfCanvasViewer } from './PdfCanvasViewer'

let root: Root
let host: HTMLDivElement
let width: number
let resize: () => void
let disconnect: ReturnType<typeof vi.fn>
let tasks: { cancel: ReturnType<typeof vi.fn>; resolve: () => void }[]
const flush = async () => {
  await act(async () => { await Promise.resolve() })
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  width = 600
  tasks = []
  disconnect = vi.fn()
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback: () => void) { resize = callback }
    observe = vi.fn()
    disconnect = disconnect
  })
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => width)
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ setTransform: vi.fn() } as unknown as CanvasRenderingContext2D)
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true,
    headers: { get: () => 'bytes 0-0/1' },
    arrayBuffer: async () => new ArrayBuffer(1),
  }))
  pdf.getDocument.mockReturnValue({
    promise: Promise.resolve({ numPages: 3, getPage: pdf.getPage, destroy: pdf.destroy }),
  })
  pdf.getPage.mockResolvedValue({
    getViewport: ({ scale }: { scale: number }) => ({ width: 600 * scale, height: 800 * scale, scale }),
    render: pdf.render,
    getTextContent: async () => ({ items: [] }),
  })
  pdf.render.mockImplementation(() => {
    let resolve!: () => void
    const promise = new Promise<void>(done => { resolve = done })
    const cancel = vi.fn(resolve)
    tasks.push({ cancel, resolve })
    return { promise, cancel }
  })
  pdf.textRender.mockResolvedValue(undefined)
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('debounces container width changes, cancels the prior render and redraws at the new width', async () => {
  await act(async () => root.render(<PdfCanvasViewer materialId={1} />))
  await flush()
  expect(pdf.render).toHaveBeenCalledTimes(1)
  const initialWidth = host.querySelector('canvas')!.width
  vi.useFakeTimers()
  width = 360
  await act(async () => { resize(); resize(); vi.advanceTimersByTime(99) })
  expect(pdf.render).toHaveBeenCalledTimes(1)
  await act(async () => { vi.advanceTimersByTime(1) })
  expect(tasks[0].cancel).toHaveBeenCalledOnce()
  expect(pdf.render).toHaveBeenCalledTimes(2)
  expect(host.querySelector('canvas')!.width).toBeLessThan(initialWidth)
})

it('waits for cancelled rendering to settle before reusing the canvas', async () => {
  await act(async () => root.render(<PdfCanvasViewer materialId={1} />))
  await flush()
  tasks[0].cancel.mockImplementation(() => {})
  await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="放大页面"]')!.click())
  expect(tasks[0].cancel).toHaveBeenCalledOnce()
  expect(pdf.render).toHaveBeenCalledTimes(1)
  await act(async () => tasks[0].resolve())
  expect(pdf.render).toHaveBeenCalledTimes(2)
})

it('disconnects resize observation, clears debounce and cancels rendering on unmount', async () => {
  await act(async () => root.render(<PdfCanvasViewer materialId={1} />))
  await flush()
  vi.useFakeTimers()
  resize()
  await act(async () => root.unmount())
  expect(tasks[0].cancel).toHaveBeenCalledOnce()
  expect(pdf.destroy).toHaveBeenCalledOnce()
  expect(disconnect).toHaveBeenCalledOnce()
  await act(async () => vi.runAllTimers())
  expect(pdf.render).toHaveBeenCalledTimes(1)
})

it('does not render at zero width or after an unmounted getPage completes', async () => {
  width = 0
  await act(async () => root.render(<PdfCanvasViewer materialId={1} />))
  await flush()
  expect(pdf.render).not.toHaveBeenCalled()
  let resolve!: (value: unknown) => void
  pdf.getPage.mockReturnValue(new Promise(done => { resolve = done }))
  vi.useFakeTimers()
  width = 400
  await act(async () => { resize(); vi.runAllTimers() })
  await act(async () => root.unmount())
  await act(async () => resolve({ getViewport: vi.fn() }))
  expect(pdf.render).not.toHaveBeenCalled()
})

it('resets page and zoom when switching materials', async () => {
  await act(async () => root.render(<PdfCanvasViewer materialId={1} />))
  await flush()
  await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="下一页"]')!.click())
  await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="放大页面"]')!.click())
  await act(async () => root.render(<PdfCanvasViewer materialId={2} />))
  await flush()
  expect(host.querySelector<HTMLInputElement>('input')!.value).toBe('1')
  expect(host.textContent).toContain('110%')
  // 连续滚动：所有页面框都挂载在同一个 stage 内，按页联动渲染。
  expect(host.querySelectorAll('[data-page]').length).toBe(3)
})

it('retains external target-page navigation including repeated jumps', async () => {
  await act(async () => root.render(<PdfCanvasViewer materialId={1} targetPage={3} targetPageKey={1} />))
  await flush()
  expect(host.querySelector<HTMLInputElement>('input')!.value).toBe('3')
  await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="上一页"]')!.click())
  expect(host.querySelector<HTMLInputElement>('input')!.value).toBe('2')
  await act(async () => root.render(<PdfCanvasViewer materialId={1} targetPage={3} targetPageKey={2} />))
  expect(host.querySelector<HTMLInputElement>('input')!.value).toBe('3')
})

it('destroys an in-flight loading task on unmount without writing back later', async () => {
  let resolve!: (value: unknown) => void
  const destroyLoading = vi.fn()
  pdf.getDocument.mockReturnValue({
    promise: new Promise(done => { resolve = done }),
    destroy: destroyLoading,
  })
  const onPageChange = vi.fn()
  await act(async () => root.render(<PdfCanvasViewer materialId={1} onPageChange={onPageChange} />))
  await flush()
  await act(async () => root.unmount())
  expect(destroyLoading).toHaveBeenCalledOnce()
  await act(async () => resolve({ destroy: pdf.destroy, numPages: 3 }))
  expect(pdf.destroy).toHaveBeenCalledOnce()
  expect(onPageChange).not.toHaveBeenCalled()
  expect(pdf.render).not.toHaveBeenCalled()
})

it('searches every page and jumps to the first hit', async () => {
  const pageText = (items: string[]) => ({ items: items.map(str => ({ str })) })
  pdf.getPage.mockImplementation(async (pageNumber: number) => ({
    getViewport: ({ scale }: { scale: number }) => ({ width: 600 * scale, height: 800 * scale, scale }),
    render: pdf.render,
    getTextContent: async () =>
      pageNumber === 2 ? pageText(['KV ', 'Cache ', '分页 是 ', '什么']) : pageText(['封面']),
  }))
  await act(async () => root.render(<PdfCanvasViewer materialId={1} />))
  await flush()
  await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="在文档中检索"]')!.click())
  const search = host.querySelector<HTMLInputElement>('[aria-label="检索全文"]')
  expect(search).toBeTruthy()
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setter.call(search!, 'cache 分页')
    search!.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    search!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
  })
  await flush()
  await flush()
  expect(host.querySelector<HTMLInputElement>('input[aria-label="当前页码"]')!.value).toBe('2')
  expect(host.textContent).toContain('1/1')
})

it('reports a miss and closes the search bar', async () => {
  await act(async () => root.render(<PdfCanvasViewer materialId={1} />))
  await flush()
  await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="在文档中检索"]')!.click())
  const search = host.querySelector<HTMLInputElement>('[aria-label="检索全文"]')!
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setter.call(search, '不存在的词')
    search.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
  })
  await flush()
  await flush()
  expect(host.textContent).toContain('没有找到')
  await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="关闭检索"]')!.click())
  expect(host.querySelector('[aria-label="检索全文"]')).toBeNull()
})
