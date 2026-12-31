import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiRequestError } from '../../services/apiClient'
import type { MaterialChapter, MaterialItem, MaterialOcrStatus } from '../../services/materialApi'
import { useShell } from '../../app/shell/shellStore'
import { ScannedPdfOcrBar } from './ScannedPdfOcrBar'
import { ConnectAIPanel } from '../onboarding/ConnectAIPanel'
import { OnboardingDialog } from '../onboarding/OnboardingDialog'

;(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const ocrMocks = vi.hoisted(() => ({
  getMaterialOcrStatus: vi.fn(),
  startMaterialOcr: vi.fn(),
  cancelMaterialOcrJob: vi.fn(),
}))

const aiMocks = vi.hoisted(() => ({
  quickConnectAI: vi.fn(),
  updateProvider: vi.fn(),
  notifyAIProvidersUpdated: vi.fn(),
  getAllProviders: vi.fn(),
}))

const sysMocks = vi.hoisted(() => ({
  getPublicSystemConfig: vi.fn(),
  getOnboardingStatus: vi.fn(),
  seedDemoWorkspace: vi.fn(),
}))

vi.mock('../../services/materialApi', async () => {
  const actual = await vi.importActual<typeof import('../../services/materialApi')>('../../services/materialApi')
  return {
    ...actual,
    getMaterialOcrStatus: ocrMocks.getMaterialOcrStatus,
    startMaterialOcr: ocrMocks.startMaterialOcr,
    cancelMaterialOcrJob: ocrMocks.cancelMaterialOcrJob,
  }
})

vi.mock('../../services/aiSettingsApi', async () => {
  const actual = await vi.importActual<typeof import('../../services/aiSettingsApi')>('../../services/aiSettingsApi')
  return {
    ...actual,
    quickConnectAI: aiMocks.quickConnectAI,
    updateProvider: aiMocks.updateProvider,
    notifyAIProvidersUpdated: aiMocks.notifyAIProvidersUpdated,
    getAllProviders: aiMocks.getAllProviders,
  }
})

vi.mock('../../services/systemApi', () => ({
  getPublicSystemConfig: sysMocks.getPublicSystemConfig,
  getOnboardingStatus: sysMocks.getOnboardingStatus,
  seedDemoWorkspace: sysMocks.seedDemoWorkspace,
}))

vi.mock('../../services/coachApi', () => ({
  completeProactivityOnboarding: vi.fn().mockResolvedValue({}),
}))

function makePdf(id: number, extra: Partial<MaterialItem> = {}): MaterialItem {
  return {
    id,
    title: '概率统计教材.pdf',
    file_type: 'pdf',
    content: '## 目录骨架\n- 第 1 部分（第 1–25 页） (P.1–25)\n- 第 2 部分（第 26–50 页） (P.26–50)',
    content_status: 'partial',
    outline_status: 'scanned',
    page_count: 180,
    created_at: '2026-12-15T00:00:00Z',
    updated_at: '2026-12-15T00:00:00Z',
    ...extra,
  }
}

function makeStatus(extra: Partial<MaterialOcrStatus> = {}): MaterialOcrStatus {
  return {
    material_id: 42,
    is_scanned: true,
    page_count: 180,
    recognized_pages: 0,
    recognized_page_numbers: [],
    thin_doc_threshold: 15,
    active_job: null,
    latest_job: null,
    ...extra,
  }
}

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  vi.clearAllMocks()
  sysMocks.getPublicSystemConfig.mockResolvedValue({ onboarding_ai_guide: null })
  sysMocks.getOnboardingStatus.mockResolvedValue({ completed_steps: [], counts: {} })
  aiMocks.getAllProviders.mockResolvedValue([])
})

afterEach(async () => {
  await act(async () => {
    root.unmount()
  })
  host.remove()
  document.querySelectorAll('[data-radix-portal]').forEach(el => el.remove())
  useShell.setState({ onboardingOpen: false })
  vi.useRealTimers()
})

function findButton(label: string): HTMLButtonElement | undefined {
  return Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(b =>
    b.textContent?.includes(label),
  )
}

describe('Report A: scanned PDF OCR bar & onboarding fixes', () => {
  it('treats synthetic 25-page placeholder chunks on a 180-page scanned PDF as TOC-needed and requests only page 42 on single-page OCR', async () => {
    const status = makeStatus({ material_id: 42, page_count: 180, recognized_pages: 0 })
    ocrMocks.getMaterialOcrStatus.mockResolvedValue(status)
    ocrMocks.startMaterialOcr.mockResolvedValue({ ok: true, job: null, status })

    const placeholderChapters: MaterialChapter[] = Array.from({ length: 8 }, (_, idx) => {
      const start = idx * 25 + 1
      const end = Math.min(180, start + 24)
      return { id: 100 + idx, title: `第 ${idx + 1} 部分（第 ${start}–${end} 页）`, page_start: start, page_end: end }
    })

    await act(async () => {
      root.render(
        <ScannedPdfOcrBar
          material={makePdf(42)}
          chapters={placeholderChapters}
          currentPage={42}
        />,
      )
    })
    await act(async () => {
      await Promise.resolve()
    })

    // Must NOT force a 25-page chunk button as the only option; both TOC and current page must be available
    expect(findButton('先识别目录页（前 8 页）')).toBeTruthy()
    expect(findButton('识别本章（第 1–25 页')).toBeUndefined()
    const singlePageBtn = findButton('仅识别当前页')
    expect(singlePageBtn).toBeTruthy()

    await act(async () => {
      singlePageBtn!.click()
    })
    expect(ocrMocks.startMaterialOcr).toHaveBeenCalledWith(42, {
      scope: 'pages',
      start_page: 42,
      end_page: 42,
    })
  })

  it('offers editable 50-page custom range for a 90-page bookmarked chapter and hides model-config link on page-limit errors', async () => {
    const status = makeStatus({ material_id: 55, page_count: 180, recognized_pages: 0 })
    ocrMocks.getMaterialOcrStatus.mockResolvedValue(status)
    ocrMocks.startMaterialOcr.mockRejectedValue(
      new ApiRequestError('单次章节识别最多支持 50 页，请改用自定义页码范围分段识别', { status: 400 }),
    )

    const longChapters: MaterialChapter[] = [
      { id: 701, title: '第一章 概率基础', page_start: 1, page_end: 90 },
      { id: 702, title: '第二章 随机变量', page_start: 91, page_end: 180 },
    ]

    await act(async () => {
      root.render(
        <ScannedPdfOcrBar
          material={makePdf(55)}
          chapters={longChapters}
          currentPage={10}
        />,
      )
    })
    await act(async () => {
      await Promise.resolve()
    })

    const rangeBtn = findButton('识别第 1–50 页（共 50 页）')
    expect(rangeBtn).toBeTruthy()

    await act(async () => {
      rangeBtn!.click()
    })
    expect(ocrMocks.startMaterialOcr).toHaveBeenCalledWith(55, {
      scope: 'pages',
      start_page: 1,
      end_page: 50,
    })
    // Page-limit error must NOT misdirect user to configure vision OCR model
    expect(host.textContent).toContain('单次章节识别最多支持 50 页')
    expect(findButton('去配置视觉 OCR 模型')).toBeUndefined()
  })

  it('auto-expands Model ID field on model_required error and passes manual model ID to quickConnectAI', async () => {
    vi.useFakeTimers()
    aiMocks.quickConnectAI
      .mockRejectedValueOnce(new ApiRequestError('该服务未开放模型列表接口，请在高级选项中填写模型 ID 后重试', { status: 400, code: 'model_required' }))
      .mockResolvedValueOnce({
        provider_name: 'custom_1',
        display_name: 'Custom',
        api_protocol: 'chat_completions',
        model: 'custom-chat-v1',
        models: ['custom-chat-v1'],
        recommended_models: ['custom-chat-v1'],
        detected: true,
        connected: true,
      })

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    await act(async () => {
      root.render(
        <QueryClientProvider client={qc}>
          <ConnectAIPanel />
        </QueryClientProvider>,
      )
    })

    // Advanced Model ID input starts collapsed
    expect(host.querySelector('#connect-ai-model-id')).toBeNull()

    const keyInput = host.querySelector<HTMLInputElement>('#connect-ai-api-key')!
    expect(keyInput).toBeTruthy()
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setter.call(keyInput, 'sk-custom-relay-1234567890')
      keyInput.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const connectBtn = findButton('手动连接')!
    expect(connectBtn).toBeTruthy()
    await act(async () => {
      connectBtn.click()
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(650)
    })

    // First attempt failed with model_required -> advanced section auto-expands revealing Model ID input!
    const modelInput = host.querySelector<HTMLInputElement>('#connect-ai-model-id')!
    expect(modelInput).toBeTruthy()

    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
      setter.call(modelInput, 'custom-chat-v1')
      modelInput.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const retryConnectBtn = findButton('手动连接')!
    expect(retryConnectBtn).toBeTruthy()
    await act(async () => {
      retryConnectBtn.click()
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(650)
    })

    const calls = aiMocks.quickConnectAI.mock.calls
    const firstPayload = calls[0][0]
    const lastPayload = calls[calls.length - 1][0]
    expect(aiMocks.quickConnectAI).toHaveBeenLastCalledWith(
      expect.objectContaining({
        api_key: 'sk-custom-relay-1234567890',
        base_url: undefined,
        provider_hint: undefined,
        model: 'custom-chat-v1',
        client_session_id: firstPayload.client_session_id,
      }),
      expect.any(AbortSignal),
    )
    expect(lastPayload.attempt).toBeGreaterThan(firstPayload.attempt)
  })

  it('offers a direct 用我的教材 upload button in OnboardingDialog routing to /materials?upload=1', async () => {
    let currentPath = '/'
    function LocationProbe() {
      const loc = useLocation()
      currentPath = `${loc.pathname}${loc.search}`
      return null
    }

    useShell.setState({ onboardingOpen: true })
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    await act(async () => {
      root.render(
        <QueryClientProvider client={qc}>
          <MemoryRouter initialEntries={['/today']}>
            <LocationProbe />
            <OnboardingDialog />
          </MemoryRouter>
        </QueryClientProvider>,
      )
    })

    const uploadBtn = findButton('用我的教材')
    expect(uploadBtn).toBeTruthy()
    await act(async () => {
      uploadBtn!.click()
    })
    expect(currentPath).toBe('/materials?upload=1')
  })
})
