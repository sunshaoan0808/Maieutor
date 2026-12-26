import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const paperApi = vi.hoisted(() => ({ searchPapers: vi.fn(), importPaper: vi.fn() }))
vi.mock('./paperApi', () => paperApi)
vi.mock('../../ui/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { PaperSearchDialog } from './PaperSearchDialog'

const paper = {
  paper_id: 'W1',
  title: 'Active Retrieval Augmented Generation',
  authors: ['Alice', 'Bob'],
  year: 2023,
  venue: 'EMNLP',
  doi: '10.1/x',
  abstract: 'Retrieval augmented generation improves factuality.',
  cited_by_count: 42,
  is_oa: true,
  pdf_url: 'https://example.org/paper.pdf',
  landing_url: 'https://example.org/paper',
  source: 'openalex',
}

let root: Root
let host: HTMLDivElement
let onImported: (id: number) => void
let onOpenChange: (open: boolean) => void

async function flush() {
  await act(async () => {
    await Promise.resolve()
  })
}

async function show() {
  await act(async () => {
    root.render(
      <PaperSearchDialog open onOpenChange={onOpenChange} onImported={onImported} />,
    )
  })
  await flush()
}

function typeInto(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
  setter?.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  paperApi.searchPapers.mockReset()
  paperApi.importPaper.mockReset()
  onImported = vi.fn()
  onOpenChange = vi.fn()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.querySelectorAll('[data-radix-portal]').forEach(node => node.remove())
})

it('searches papers and imports the selected PDF as a material', async () => {
  paperApi.searchPapers.mockResolvedValue({ items: [paper] })
  paperApi.importPaper.mockResolvedValue({ id: 88, title: paper.title, duplicate: false })
  await show()

  const input = document.querySelector('input[aria-label="搜索论文关键词"]') as HTMLInputElement
  await act(async () => typeInto(input, 'retrieval augmented generation'))
  const form = input.closest('form')!
  await act(async () => {
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
  await flush()

  expect(paperApi.searchPapers).toHaveBeenCalledWith('retrieval augmented generation')
  expect(document.body.textContent).toContain(paper.title)
  expect(document.body.textContent).toContain('Alice, Bob · 2023 · EMNLP · 被引 42')

  const download = Array.from(document.querySelectorAll('button')).find(
    button => button.textContent?.includes('下载并学习'),
  ) as HTMLButtonElement
  await act(async () => download.click())
  await flush()

  expect(paperApi.importPaper).toHaveBeenCalledWith({
    title: paper.title,
    pdf_url: paper.pdf_url,
    sync_to_rag: true,
  })
  expect(onImported).toHaveBeenCalledWith(88)
})

it('shows upstream search errors and papers without an open PDF', async () => {
  paperApi.searchPapers.mockResolvedValue({
    items: [{ ...paper, paper_id: 'W2', pdf_url: null, is_oa: false }],
  })
  await show()
  const input = document.querySelector('input[aria-label="搜索论文关键词"]') as HTMLInputElement
  await act(async () => typeInto(input, 'graph'))
  await act(async () => {
    input.closest('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
  await flush()
  expect(document.body.textContent).toContain('无开放获取 PDF')
  expect(Array.from(document.querySelectorAll('button')).some(b => b.textContent?.includes('下载并学习'))).toBe(false)

  paperApi.searchPapers.mockRejectedValue(new Error('openalex down'))
  await act(async () => typeInto(input, 'diffusion'))
  await act(async () => {
    input.closest('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
  await flush()
  expect(document.body.textContent).toContain('openalex down')
  expect(document.body.textContent).not.toContain('没有找到匹配的论文')
})
