import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'

const api = vi.hoisted(() => ({
  listMaterials: vi.fn(),
  getMaterial: vi.fn(),
  materialFileUrl: vi.fn((id: number) => `/api/materials/${id}/file`),
}))
vi.mock('../../services/materialApi', () => api)

import { SourceReaderPanel } from './SourceReaderPanel'

const fsModule = 'node:fs'
const { readFileSync } = await import(/* @vite-ignore */ fsModule) as {
  readFileSync(path: string, encoding: 'utf8'): string
}
const sourceReaderCss = readFileSync('src/features/coach/sourceReader.module.css', 'utf8')

const mdMaterial = {
  id: 11,
  title: 'Transformer 笔记.md',
  file_type: 'md',
  content: '# Attention\n\n缩放点积注意力通过除以根号 dk 来稳定梯度。',
  created_at: '2026-11-24T00:00:00Z',
  updated_at: '2026-11-24T00:00:00Z',
}

let host: HTMLDivElement
let root: Root
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  api.listMaterials.mockReset().mockResolvedValue([mdMaterial])
  api.getMaterial.mockReset().mockResolvedValue(mdMaterial)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
})

it('renders selected markdown material and triggers quick deepread/mindmap actions', async () => {
  const onQuickSkill = vi.fn()
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <SourceReaderPanel
            materialId={11}
            onSelectMaterial={vi.fn()}
            onClose={vi.fn()}
            onOpenInLibrary={vi.fn()}
            onAskSelection={vi.fn()}
            onDeepReadSelection={vi.fn()}
            onQuoteSelection={vi.fn()}
            onQuickSkill={onQuickSkill}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    )
  })
  await act(async () => { await new Promise(r => setTimeout(r, 40)) })

  expect(host.textContent).toContain('Transformer 笔记')
  expect(host.textContent).toContain('缩放点积注意力')

  const mindmapBtn = [...host.querySelectorAll<HTMLButtonElement>('button')]
    .find(b => b.textContent?.includes('思维导图'))
  expect(mindmapBtn).toBeTruthy()
  await act(async () => mindmapBtn!.click())
  expect(onQuickSkill).toHaveBeenCalledWith('mindmap', expect.objectContaining({ id: 11 }))
})

it('renders standalone image materials directly in SourceReaderPanel without PDF empty fallback', async () => {
  const imgMaterial = {
    id: 22,
    title: '系统架构图.png',
    file_type: 'png',
    content: null,
    content_status: 'image',
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
  }
  api.listMaterials.mockReset().mockResolvedValue([imgMaterial])
  api.getMaterial.mockReset().mockResolvedValue(imgMaterial)

  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <SourceReaderPanel
            materialId={22}
            onSelectMaterial={vi.fn()}
            onClose={vi.fn()}
            onOpenInLibrary={vi.fn()}
            onAskSelection={vi.fn()}
            onDeepReadSelection={vi.fn()}
            onQuoteSelection={vi.fn()}
            onQuickSkill={vi.fn()}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    )
  })
  await act(async () => { await new Promise(r => setTimeout(r, 40)) })

  const img = host.querySelector<HTMLImageElement>('img[src="/api/materials/22/file"]')
  expect(img).toBeTruthy()
  expect(host.textContent).not.toContain('没有可显示的文本内容')
})

it('renders a non-shrinking scrollable TOC for multi-heading materials and jumps on click', async () => {
  const headings = Array.from({ length: 16 }, (_, i) => {
    const level = i === 0 ? '#' : i % 4 === 0 ? '##' : '###'
    return `${level} 第 ${i + 1} 节 上下文工程要点\n\n正文段落 ${i + 1}。`
  }).join('\n\n')
  const multiHeadingMaterial = { ...mdMaterial, id: 33, title: '02-第02章-上下文工程.md', content: headings }
  api.listMaterials.mockResolvedValue([multiHeadingMaterial])
  api.getMaterial.mockResolvedValue(multiHeadingMaterial)

  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <SourceReaderPanel
            materialId={33}
            onSelectMaterial={vi.fn()}
            onClose={vi.fn()}
            onOpenInLibrary={vi.fn()}
            onAskSelection={vi.fn()}
            onDeepReadSelection={vi.fn()}
            onQuoteSelection={vi.fn()}
            onQuickSkill={vi.fn()}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    )
  })
  await act(async () => { await new Promise(r => setTimeout(r, 40)) })

  const tocToggle = [...host.querySelectorAll<HTMLButtonElement>('button')]
    .find(b => b.textContent?.includes('章节目录'))
  expect(tocToggle).toBeTruthy()
  expect(tocToggle!.getAttribute('aria-expanded')).toBe('false')

  await act(async () => tocToggle!.click())
  expect(tocToggle!.getAttribute('aria-expanded')).toBe('true')

  const nav = host.querySelector('nav[aria-label="文档目录"]')
  expect(nav).toBeTruthy()
  const items = [...nav!.querySelectorAll<HTMLButtonElement>('button')]
  expect(items.length).toBe(16)
  expect(items[0].getAttribute('title')).toBe('第 1 节 上下文工程要点')
  expect(items[0].getAttribute('data-level')).toBe('1')
  expect(items[4].getAttribute('data-level')).toBe('2')

  // Guard against Flexbox vertical squishing regression in sourceReader.module.css.
  expect(sourceReaderCss).toMatch(/\.outline\s*\{[^}]*flex:\s*none/)
  expect(sourceReaderCss).toMatch(/\.outlineItem\s*\{[^}]*flex:\s*none/)

  await act(async () => items[5].click())
  expect(host.querySelector('nav[aria-label="文档目录"]')).toBeNull()
  expect(tocToggle!.getAttribute('aria-expanded')).toBe('false')
})
