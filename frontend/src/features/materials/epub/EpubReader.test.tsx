/**
 * EpubReader 组件验收：真书 → fetch mock → 挂载后工具栏出现章节计数、翻节能前进。
 *
 *   EPUB_SAMPLES=/root/inbox/books/11.epub npx vitest run src/features/materials/epub/EpubReader.test.tsx
 *
 * 工程里没装 @testing-library/react（现有组件测试都是 createRoot + act 手搓），这里沿用同一套。
 * iframe 的正文写入属于浏览器行为，jsdom 不实现 browsing context，正文渲染靠人工复核；
 * 这里锁的是「解析 → 状态 → 交互」这条链。
 */
import { readFileSync } from 'node:fs'
import { act, type ReactElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { EpubReader } from './EpubReader'
import { getReadingProgress, saveReadingProgress } from '../../../services/readerStateApi'

vi.mock('../../../services/materialApi', () => ({
  materialFileUrl: (materialId: number) => `/api/materials/${materialId}/file`,
}))

vi.mock('../../../services/readerStateApi', () => ({
  getReadingProgress: vi.fn(),
  saveReadingProgress: vi.fn(),
}))

// React 18 的 act 需要这个开关，否则每次 act 都打警告
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const sample = (process.env.EPUB_SAMPLES ?? '').split(/[:,]/)[0]?.trim()

let container: HTMLDivElement
let root: Root | null = null

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

async function mount(ui: ReactElement) {
  await act(async () => {
    root = createRoot(container)
    root.render(ui)
  })
}

/** 轮询到条件成立；测试里没有 testing-library 的 waitFor，只能自己等。 */
async function waitFor<T>(probe: () => T | null | undefined, timeoutMs = 8000): Promise<T> {
  const started = Date.now()
  for (;;) {
    const value = probe()
    if (value) return value
    if (Date.now() - started > timeoutMs) throw new Error('等待超时')
    await act(async () => {
      await sleep(40)
    })
  }
}

const counterText = () =>
  [...container.querySelectorAll('span')]
    .map((node) => (node.textContent ?? '').trim())
    .find((text) => /^\d+\/\d+$/.test(text))

const buttonByText = (text: string) =>
  [...container.querySelectorAll('button')].find((node) => (node.textContent ?? '').trim() === text)

const stubEpubFetch = (body: ArrayBuffer | Uint8Array) => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(body as BodyInit, { status: 200 })),
  )
}

const toArrayBuffer = (path: string): ArrayBuffer => {
  const bytes = readFileSync(path)
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer
}

describe.skipIf(!sample)('EpubReader', () => {
  beforeEach(() => {
    container = document.createElement('div')
    document.body.append(container)
    vi.mocked(getReadingProgress).mockReset().mockResolvedValue({
      material_id: 42,
      offset: 0,
      percent: 0,
      mode: null,
      updated_at: '2026-12-13T00:00:00Z',
    })
    vi.mocked(saveReadingProgress).mockReset().mockResolvedValue({
      material_id: 42,
      offset: 0,
      percent: 0,
      mode: 'epub',
      updated_at: '2026-12-13T00:00:00Z',
    })
  })

  afterEach(() => {
    act(() => {
      root?.unmount()
    })
    root = null
    container.remove()
    vi.unstubAllGlobals()
  })

  it('挂载后显示 1/N 章节计数，点下一节变 2/N', async () => {
    stubEpubFetch(toArrayBuffer(sample))
    await mount(<EpubReader materialId={42} title="测试书" />)

    expect(await waitFor(counterText)).toMatch(/^1\/\d+$/)

    const next = buttonByText('下一节')
    expect(next, '没找到「下一节」按钮').toBeTruthy()
    expect((next as HTMLButtonElement).disabled).toBe(false)

    await act(async () => {
      (next as HTMLButtonElement).click()
    })

    expect(await waitFor(() => (/^2\/\d+$/.test(counterText() ?? '') ? counterText() : null))).toMatch(/^2\/\d+$/)
  })

  it('后端有 epub 进度时直接跳到那一节（跨设备续读）', async () => {
    vi.mocked(getReadingProgress).mockResolvedValue({
      material_id: 42,
      offset: 2,
      percent: 21.4,
      chapter_title: '第三章',
      mode: 'epub',
      updated_at: '2026-12-13T00:00:00Z',
    })
    stubEpubFetch(toArrayBuffer(sample))
    await mount(<EpubReader materialId={42} title="测试书" />)

    expect(await waitFor(() => (/^3\/\d+$/.test(counterText() ?? '') ? counterText() : null))).toMatch(/^3\/\d+$/)
  })

  it('后端还不认识 epub（mode 为空）时也能按 offset 续读', async () => {
    vi.mocked(getReadingProgress).mockResolvedValue({
      material_id: 42,
      offset: 1,
      percent: 14.3,
      mode: null,
      updated_at: '2026-12-13T00:00:00Z',
    })
    stubEpubFetch(toArrayBuffer(sample))
    await mount(<EpubReader materialId={42} title="测试书" />)

    expect(await waitFor(() => (/^2\/\d+$/.test(counterText() ?? '') ? counterText() : null))).toMatch(/^2\/\d+$/)
  })

  it('全新打开不会把服务端进度写回 0（新设备首次进入）', async () => {
    vi.mocked(getReadingProgress).mockResolvedValue({
      material_id: 42,
      offset: 2,
      percent: 21.4,
      mode: 'epub',
      updated_at: '2026-12-13T00:00:00Z',
    })
    stubEpubFetch(toArrayBuffer(sample))
    await mount(<EpubReader materialId={42} title="测试书" />)

    expect(await waitFor(() => (/^3\/\d+$/.test(counterText() ?? '') ? counterText() : null))).toMatch(/^3\/\d+$/)
    await act(async () => {
      await sleep(1600)
    })
    expect(vi.mocked(saveReadingProgress)).not.toHaveBeenCalled()
  })

  it('翻节后按 mode=epub 写回进度，offset 是章节序号', async () => {
    stubEpubFetch(toArrayBuffer(sample))
    await mount(<EpubReader materialId={42} title="测试书" />)
    expect(await waitFor(counterText)).toMatch(/^1\/\d+$/)

    const next = buttonByText('下一节') as HTMLButtonElement
    await act(async () => {
      next.click()
    })
    expect(await waitFor(() => (/^2\/\d+$/.test(counterText() ?? '') ? counterText() : null))).toMatch(/^2\/\d+$/)

    // 防抖 1.2s
    await act(async () => {
      await sleep(1500)
    })

    const calls = vi.mocked(saveReadingProgress).mock.calls
    expect(calls.length).toBeGreaterThan(0)
    const [, payload] = calls[calls.length - 1]
    expect(payload.mode).toBe('epub')
    expect(payload.offset).toBe(1)
    expect(payload.percent).toBeGreaterThan(0)
  })

  it('不是 zip 时给出可读错误而不是白屏', async () => {
    stubEpubFetch(new Uint8Array([1, 2, 3, 4]))
    await mount(<EpubReader materialId={43} />)

    const text = await waitFor(() => {
      const node = [...container.querySelectorAll('div')].find((item) => /zip|EPUB/i.test(item.textContent ?? ''))
      return node?.textContent ?? null
    })
    expect(text).toMatch(/zip|EPUB/)
  })
})
