// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { PosterPreviewDialog, sectionLabel } from './PosterPreviewDialog'

const api = vi.hoisted(() => ({
  generatePoster: vi.fn(),
  listPosterSections: vi.fn(),
  posterUrl: vi.fn((materialId: number, section: number) =>
    `/api/materials/${materialId}/poster?section=${section}`),
}))
vi.mock('../../services/posterApi', () => api)

const RESULT = {
  available: true,
  cached: false,
  url: '/api/materials/7/poster?section=3',
  width: 1080,
  height: 1440,
}

let host: HTMLDivElement
let root: Root
const onOpenChange = vi.fn()

const settle = async () => {
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 20))
  })
}

const button = (text: string) =>
  Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(b => b.textContent?.trim() === text)!

const click = async (text: string) => {
  await act(async () => button(text).click())
  await settle()
}

const render = async (open = true) => {
  await act(async () =>
    root.render(
      <TooltipProvider>
        <PosterPreviewDialog materialId={7} section={3} open={open} onOpenChange={onOpenChange} />
      </TooltipProvider>,
    ),
  )
}

beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  api.generatePoster.mockResolvedValue(RESULT)
  api.listPosterSections.mockResolvedValue([
    { index: 3, title: '第三章 吸附平衡', chars: 12345 },
    { index: 4, title: '第四章 传质速率', chars: 8000 },
  ])
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  await render()
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

it('calls POST with the material id and section when generating', async () => {
  await click('生成海报')
  expect(api.generatePoster).toHaveBeenCalledWith(7, 3)
  expect(api.generatePoster).toHaveBeenCalledTimes(1)
})

it('shows the rendered image after success', async () => {
  await click('生成海报')
  const image = document.querySelector<HTMLImageElement>('[data-testid="poster-image"]')
  expect(image).not.toBeNull()
  expect(image?.getAttribute('src')).toBe('/api/materials/7/poster?section=3')
})

it('shows the server error message when generation fails', async () => {
  api.generatePoster.mockRejectedValue(new Error('模型超时，请稍后重试'))
  await click('生成海报')
  expect(document.body.textContent).toContain('模型超时，请稍后重试')
  expect(document.querySelector('[data-testid="poster-image"]')).toBeNull()
})

it('offers a download link pointing at the poster URL', async () => {
  await click('生成海报')
  const link = document.querySelector<HTMLAnchorElement>('[data-testid="poster-download"]')
  expect(link?.getAttribute('href')).toBe('/api/materials/7/poster?section=3')
  expect(link?.getAttribute('download')).toBe('poster-7-3.png')
})

it('calls onOpenChange(false) when closing', async () => {
  await click('关闭')
  expect(onOpenChange).toHaveBeenCalledWith(false)
})

it('未指定章节时先列章节表，点一行直接生成该章海报', async () => {
  await act(async () =>
    root.render(
      <TooltipProvider>
        <PosterPreviewDialog materialId={7} section={null} open onOpenChange={onOpenChange} />
      </TooltipProvider>,
    ),
  )
  await settle()

  expect(api.listPosterSections).toHaveBeenCalledWith(7)
  const row = document.querySelector<HTMLButtonElement>('[data-testid="poster-section-4"]')
  expect(row).toBeTruthy()
  expect(row!.textContent).toContain('第四章 传质速率')

  await act(async () => row!.click())
  await settle()

  expect(api.generatePoster).toHaveBeenCalledWith(7, 4)
  expect(document.querySelector('[data-testid="poster-image"]')).toBeTruthy()
})

it('sectionLabel 不重复前缀章节号，无章节资料按段编号', () => {
  expect(sectionLabel({ index: 3, title: '第 1 章 表面组装技术基础', chars: 8108 })).toBe(
    '第 1 章 表面组装技术基础',
  )
  expect(sectionLabel({ index: 2, title: '全文（页 8–11）', chars: 7896 })).toBe('第 2 段 · 全文（页 8–11）')
  expect(sectionLabel({ index: 4, title: 'Chapter 1: Introduction', chars: 5000 })).toBe('Chapter 1: Introduction')
})
