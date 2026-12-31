import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { MaterialSearchHit, MaterialSearchResponse } from '../../services/materialSearchApi'

const searchApi = vi.hoisted(() => ({ searchMaterialContent: vi.fn() }))
vi.mock('../../services/materialSearchApi', () => searchApi)

import { MaterialSearchPanel } from './MaterialSearchPanel'

let root: Root
let host: HTMLDivElement

function response(overrides: Partial<MaterialSearchResponse> = {}): MaterialSearchResponse {
  const hit: MaterialSearchHit = {
    index: 0,
    offset: 3,
    snippet: '前文 <em>alpha</em> 后文',
    page_no: null,
  }
  return { query: 'alpha', total: 1, items: [hit], truncated: false, ...overrides }
}

async function mount(onJump = vi.fn(), onClose = vi.fn()) {
  await act(async () => {
    root.render(
      <MaterialSearchPanel materialId={7} onJump={onJump} onClose={onClose} />,
    )
  })
  return { onJump, onClose }
}

function typeQuery(value: string) {
  const input = host.querySelector('input[aria-label="搜索正文关键词"]') as HTMLInputElement
  const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  setValue.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
  return input
}

async function submit() {
  const form = host.querySelector('form') as HTMLFormElement
  await act(async () => {
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await Promise.resolve()
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  searchApi.searchMaterialContent.mockReset()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

it('searches on submit, renders snippets/pages/counts and jumps to a hit', async () => {
  searchApi.searchMaterialContent.mockResolvedValue(response({
    total: 2,
    items: [
      { index: 0, offset: 3, snippet: '前文 <em>alpha</em> 后文', page_no: null },
      { index: 1, offset: 30, snippet: '<em>alpha</em> 与 &lt;img src=x&gt;', page_no: 3 },
    ],
  }))
  const { onJump } = await mount()

  typeQuery('alpha')
  await submit()

  expect(searchApi.searchMaterialContent).toHaveBeenCalledWith(7, 'alpha', { limit: 20, offset: 0 })
  const results = host.querySelectorAll('[data-material-search-result]')
  expect(results).toHaveLength(2)
  expect(host.textContent).toContain('共 2 条命中')
  expect(host.textContent).toContain('第 1 条 / 共 2 条')
  expect(host.textContent).toContain('第 3 页')
  expect(host.querySelector('em')?.textContent).toBe('alpha')
  expect(host.querySelector('img')).toBeNull()

  await act(async () => {
    ;(results[0] as HTMLButtonElement).click()
  })
  expect(onJump).toHaveBeenCalledWith(expect.objectContaining({ offset: 3, index: 0 }), 'alpha')
})

it('shows a no-result message with the searched term', async () => {
  searchApi.searchMaterialContent.mockResolvedValue({ query: 'zzz', total: 0, items: [], truncated: false })
  await mount()

  typeQuery('zzz')
  await submit()

  expect(host.textContent).toContain('正文里没有找到「zzz」')
})

it('shows an error with a retry action that can recover', async () => {
  searchApi.searchMaterialContent
    .mockRejectedValueOnce(new Error('网络断了'))
    .mockResolvedValueOnce(response())
  await mount()

  typeQuery('alpha')
  await submit()

  expect(host.textContent).toContain('网络断了')
  const retry = [...host.querySelectorAll('button')].find(button => button.textContent?.trim() === '重试')
  expect(retry).toBeTruthy()

  await act(async () => {
    retry!.click()
    await Promise.resolve()
  })

  expect(searchApi.searchMaterialContent).toHaveBeenCalledTimes(2)
  expect(host.querySelectorAll('[data-material-search-result]')).toHaveLength(1)
})

it('loads the next page with the current offset', async () => {
  const first = response({
    total: 25,
    truncated: true,
    items: Array.from({ length: 20 }, (_, index) => ({
      index,
      offset: index * 10,
      snippet: `<em>alpha</em> ${index}`,
      page_no: null,
    })),
  })
  const second = response({
    total: 25,
    truncated: false,
    items: Array.from({ length: 5 }, (_, index) => ({
      index: 20 + index,
      offset: 200 + index * 10,
      snippet: `<em>alpha</em> ${20 + index}`,
      page_no: null,
    })),
  })
  searchApi.searchMaterialContent
    .mockResolvedValueOnce(first)
    .mockResolvedValueOnce(second)
  await mount()

  typeQuery('alpha')
  await submit()

  const more = [...host.querySelectorAll('button')].find(button => button.textContent?.trim() === '加载更多')
  expect(more).toBeTruthy()
  await act(async () => {
    more!.click()
    await Promise.resolve()
  })

  expect(searchApi.searchMaterialContent).toHaveBeenLastCalledWith(7, 'alpha', { limit: 20, offset: 20 })
  expect(host.querySelectorAll('[data-material-search-result]')).toHaveLength(25)
  expect(host.textContent).toContain('第 25 条 / 共 25 条')
})

it('closes on Escape', async () => {
  const { onClose } = await mount()

  await act(async () => {
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
  })

  expect(onClose).toHaveBeenCalledTimes(1)
})
