import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { MaterialExtractionReport, MaterialExtractionReportResponse } from '../../services/materialApi'

const materialApi = vi.hoisted(() => ({ getMaterialExtractionReport: vi.fn() }))
vi.mock('../../services/materialApi', () => materialApi)

import { ExtractionReportPanel } from './ExtractionReportPanel'

let root: Root
let host: HTMLDivElement
let onOpenChange: (open: boolean) => void

function response(overrides: Partial<MaterialExtractionReportResponse> = {}): MaterialExtractionReportResponse {
  const report: MaterialExtractionReport = {
    verdict: 'ok',
    actions: ['坏字率 0.00%，在容差内：直接入库', '1 个字体的字形被剥离'],
    text: { chars: 249911, han_chars: 300, rare_ratio: 0.00026, map_hits: 5 },
    pages: { pages: 150, sparse_pages: 12, image_only_pages: 2 },
    fonts: {
      fonts: [
        { base_font: '/A', has_to_unicode: false },
        { base_font: '/B', has_to_unicode: true },
      ],
    },
  }
  return {
    available: true,
    report,
    title: '资料 7',
    page_count: 150,
    content_status: 'extracted',
    ...overrides,
  }
}

async function show(materialId = 7) {
  await act(async () => {
    root.render(
      <ExtractionReportPanel
        materialId={materialId}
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

it('renders the three headline numbers with thousands separators', async () => {
  materialApi.getMaterialExtractionReport.mockResolvedValue(response())
  await show()

  expect(document.querySelector('[data-testid="report-stat-chars"]')?.textContent).toContain('249,911')
  expect(document.querySelector('[data-testid="report-stat-pages"]')?.textContent).toContain('150')
  expect(document.querySelector('[data-testid="report-stat-image"]')?.textContent).toContain('2')
  expect(text()).toContain('在容差内：直接入库')
})

it('maps every known verdict to Chinese and falls back to 未知', async () => {
  const mappings: Array<[string, string]> = [
    ['ok', '解析良好'],
    ['repair_with_map', '已按字形映射修复'],
    ['clean', '已清理'],
    ['scanned', '扫描件需要 OCR'],
    ['something_else', '未知'],
  ]
  for (let index = 0; index < mappings.length; index += 1) {
    const [verdict, label] = mappings[index]
    materialApi.getMaterialExtractionReport.mockResolvedValue(
      response({ report: { ...response().report, verdict } }),
    )
    await show(100 + index)
    expect(document.querySelector('[data-testid="extraction-verdict"]')?.textContent).toContain(label)
  }
})

it('shows the empty state when no report is available', async () => {
  materialApi.getMaterialExtractionReport.mockResolvedValue(
    response({ available: false, report: null }),
  )
  await show()

  expect(text()).toContain('这份资料还没有解析报告')
  expect(document.querySelector('[data-testid="extraction-verdict"]')).toBeNull()
})

it('treats a malformed report payload as an empty state instead of crashing', async () => {
  materialApi.getMaterialExtractionReport.mockResolvedValue(
    response({ available: true, report: '{bad json' as unknown as MaterialExtractionReport }),
  )
  await show()

  expect(text()).toContain('这份资料还没有解析报告')
  expect(document.querySelector('[data-testid="extraction-verdict"]')).toBeNull()
})

it('calls onOpenChange(false) when the close button is clicked', async () => {
  materialApi.getMaterialExtractionReport.mockResolvedValue(response())
  await show()

  const close = document.querySelector('button[aria-label="关闭解析质检"]') as HTMLButtonElement | null
  expect(close).toBeTruthy()
  await act(async () => close!.click())

  expect(onOpenChange).toHaveBeenCalledWith(false)
})

it('counts only fonts without a ToUnicode map as stripped', async () => {
  materialApi.getMaterialExtractionReport.mockResolvedValue(response({
    report: {
      ...response().report,
      fonts: {
        fonts: [
          { base_font: '/A', has_to_unicode: false },
          { base_font: '/B', has_to_unicode: false },
          { base_font: '/C', has_to_unicode: true },
          { base_font: '/D', has_to_unicode: null },
        ],
      },
    },
  }))
  await show()

  expect(document.querySelector('[data-testid="report-quality-fonts"]')?.textContent).toContain('2')
  expect(document.querySelector('[data-testid="report-quality-rare"]')?.textContent).toContain('0.03%')
  expect(document.querySelector('[data-testid="report-quality-map"]')?.textContent).toContain('5')
  expect(document.querySelector('[data-testid="report-quality-sparse"]')?.textContent).toContain('12')
})
