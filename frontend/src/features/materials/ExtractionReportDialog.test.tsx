import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { MaterialExtractionReport, MaterialExtractionReportResponse } from '../../services/materialApi'

const materialApi = vi.hoisted(() => ({ getMaterialExtractionReport: vi.fn() }))
vi.mock('../../services/materialApi', () => materialApi)

import { ExtractionReportDialog } from './ExtractionReportDialog'

let root: Root
let host: HTMLDivElement
let onOpenChange: (open: boolean) => void

function response(overrides: Partial<MaterialExtractionReportResponse> = {}): MaterialExtractionReportResponse {
  const report: MaterialExtractionReport = {
    verdict: 'needs_review',
    actions: ['建议人工核对关键段落'],
    text: {
      chars: 12000,
      han_chars: 9000,
      rare_ratio: 0.0123,
      map_hits: 4,
      samples: [{ char: '锟', count: 2, context: '锟斤拷' }],
    },
    pages: { pages: 30, sparse_pages: 2, image_only_pages: 3, image_only_ratio: 0.1 },
    fonts: { fonts: [{ base_font: '/A', has_to_unicode: false }] },
    repair: { applied: true, rules: 2, total: 4 },
  }
  return { available: true, report, title: '资料 7', page_count: 30, content_status: 'extracted', ...overrides }
}

async function show(materialId = 7) {
  await act(async () => {
    root.render(
      <ExtractionReportDialog
        materialId={materialId}
        materialTitle="资料 7"
        open
        onOpenChange={onOpenChange}
      />,
    )
  })
  await act(async () => {
    await Promise.resolve()
  })
}

function text() {
  return document.body.textContent ?? ''
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  materialApi.getMaterialExtractionReport.mockReset()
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

it('renders verdict, text accuracy and details', async () => {
  materialApi.getMaterialExtractionReport.mockResolvedValue(response())
  await show()

  expect(text()).toContain('解析需复核')
  expect(text()).toContain('12,000')
  expect(text()).toContain('98.77%')
  expect(text()).toContain('建议人工核对关键段落')
  expect(text()).toContain('锟斤拷')
})

it('maps every verdict to Chinese and falls back to unknown', async () => {
  const mappings: Array<[string, string]> = [
    ['ok', '文字层正常'],
    ['repair_with_map', '已自动修正'],
    ['needs_review', '解析需复核'],
    ['ocr_recommended', '文字层不可靠，建议 OCR'],
    ['something_else', '未知'],
  ]
  for (const [verdict, label] of mappings) {
    materialApi.getMaterialExtractionReport.mockResolvedValue(
      response({ report: { ...response().report, verdict } }),
    )
    await act(async () => root.unmount())
    host.remove()
    host = document.createElement('div')
    document.body.append(host)
    root = createRoot(host)
    await show(200 + mappings.findIndex(([key]) => key === verdict))
    expect(text()).toContain(label)
    document.querySelectorAll('[data-radix-portal]').forEach(node => node.remove())
  }
})

it('shows empty state when no report is available', async () => {
  materialApi.getMaterialExtractionReport.mockResolvedValue(
    response({ available: false, report: null }),
  )
  await show()

  expect(text()).toContain('这份资料暂无解析质检报告')
})

it('shows error and retries', async () => {
  materialApi.getMaterialExtractionReport
    .mockRejectedValueOnce(new Error('网络错误'))
    .mockResolvedValueOnce(response())
  await show()

  expect(text()).toContain('网络错误')
  const retry = Array.from(document.querySelectorAll('button')).find(button =>
    button.textContent?.includes('重试'),
  ) as HTMLButtonElement | undefined
  expect(retry).toBeTruthy()
  await act(async () => retry!.click())
  await act(async () => {
    await Promise.resolve()
  })
  expect(text()).toContain('解析需复核')
})

it('closes via footer button', async () => {
  materialApi.getMaterialExtractionReport.mockResolvedValue(response())
  await show()

  const close = Array.from(document.querySelectorAll('button')).find(button =>
    button.textContent?.trim() === '关闭',
  ) as HTMLButtonElement | undefined
  expect(close).toBeTruthy()
  await act(async () => close!.click())

  expect(onOpenChange).toHaveBeenCalledWith(false)
})
