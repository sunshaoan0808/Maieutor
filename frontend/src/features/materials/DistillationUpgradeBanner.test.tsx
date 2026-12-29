import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useLocaleStore } from '../../i18n'
import { toast } from '../../ui'
import type {
  DistillationUpgradeStatus,
  MaterialDistillationOverview,
} from '../../services/materialApi'
import {
  BookDistillationBar,
  DistillationUpgradeBanner,
  formatEstimatedTokens,
} from './DistillationProgressBar'

const apiMocks = vi.hoisted(() => ({
  getDistillationUpgradeStatus: vi.fn(),
  triggerLegacyDistillationUpgrade: vi.fn(),
  getMaterialDistillation: vi.fn(),
  triggerMaterialDistillation: vi.fn(),
  cancelMaterialDistillation: vi.fn(),
  disableMaterialDistillation: vi.fn(),
}))

vi.mock('../../services/materialApi', async original => ({
  ...(await original<object>()),
  getDistillationUpgradeStatus: (...args: unknown[]) => apiMocks.getDistillationUpgradeStatus(...args),
  triggerLegacyDistillationUpgrade: (...args: unknown[]) => apiMocks.triggerLegacyDistillationUpgrade(...args),
  getMaterialDistillation: (...args: unknown[]) => apiMocks.getMaterialDistillation(...args),
  triggerMaterialDistillation: (...args: unknown[]) => apiMocks.triggerMaterialDistillation(...args),
  cancelMaterialDistillation: (...args: unknown[]) => apiMocks.cancelMaterialDistillation(...args),
  disableMaterialDistillation: (...args: unknown[]) => apiMocks.disableMaterialDistillation(...args),
}))

let host: HTMLDivElement
let root: Root

function makeUpgradeStatus(overrides: Partial<DistillationUpgradeStatus> = {}): DistillationUpgradeStatus {
  return {
    current_version: 'v2',
    has_legacy_upgrades: true,
    legacy_material_count: 3,
    legacy_item_count: 11,
    legacy_folder_count: 0,
    protected_human_confirmed_count: 2,
    queued_or_running_count: 0,
    estimated_input_tokens: 14200,
    estimated_output_tokens: 4200,
    estimated_total_tokens: 18400,
    materials: [
      {
        material_id: 101,
        title: '深度学习笔记.md',
        legacy_item_count: 4,
        scopes: ['document'],
        estimated_total_tokens: 6400,
      },
    ],
    ...overrides,
  }
}

function makeMaterialOverview(
  overrides: Partial<MaterialDistillationOverview> = {},
): MaterialDistillationOverview {
  return {
    material_id: 42,
    title: '概率论与数理统计.pdf',
    ready: true,
    book: { summary_index: '全书骨架摘要', payload: {} },
    document: null,
    exam: null,
    chapters: [],
    progress: {
      doc_role: 'textbook',
      is_active: false,
      book: {
        status: 'completed',
        percent: 100,
        distilled_chapters: 5,
        total_chapters: 5,
        scanned_chapters: 0,
        running_chapters: 0,
        queued_chapters: 0,
        failed_chapters: 0,
        needs_review_chapters: 0,
        book_synthesis_status: 'ready',
        label: '已完成全书蒸馏',
        detail: '',
        can_trigger: false,
      },
      chapters: [],
      chapters_by_id: {},
    },
    upgrade_info: {
      current_version: 'v2',
      has_legacy_upgrade: true,
      legacy_item_count: 4,
      protected_human_confirmed_count: 1,
      estimated_total_tokens: 4200,
    },
    ...overrides,
  }
}

async function flushUi() {
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 20))
  })
}

function renderWithQuery(node: JSX.Element, qc?: QueryClient) {
  const client = qc ?? new QueryClient({ defaultOptions: { queries: { retry: false } } })
  act(() => {
    root.render(<QueryClientProvider client={client}>{node}</QueryClientProvider>)
  })
  return client
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  useLocaleStore.getState().setLocale('zh-CN')
  sessionStorage.clear()
  apiMocks.getDistillationUpgradeStatus.mockReset()
  apiMocks.triggerLegacyDistillationUpgrade.mockReset()
  apiMocks.getMaterialDistillation.mockReset()
  apiMocks.triggerMaterialDistillation.mockReset()
  apiMocks.cancelMaterialDistillation.mockReset()
  apiMocks.disableMaterialDistillation.mockReset()

  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  useLocaleStore.getState().setLocale('zh-CN')
  sessionStorage.clear()
  vi.restoreAllMocks()
})

describe('formatEstimatedTokens', () => {
  it('formats zero, small, thousand, and ten-thousand ranges in zh-CN and en-US', () => {
    useLocaleStore.getState().setLocale('zh-CN')
    expect(formatEstimatedTokens(0)).toBe('0')
    expect(formatEstimatedTokens(-120)).toBe('0')
    expect(formatEstimatedTokens(850)).toBe('850')
    expect(formatEstimatedTokens(4200)).toBe('4.2k')
    expect(formatEstimatedTokens(18400)).toBe('1.8 万')
    expect(formatEstimatedTokens(20000)).toBe('2 万')

    useLocaleStore.getState().setLocale('en-US')
    expect(formatEstimatedTokens(850)).toBe('850')
    expect(formatEstimatedTokens(4200)).toBe('4.2k')
    expect(formatEstimatedTokens(18400)).toBe('18.4k')
    expect(formatEstimatedTokens(1_200_000)).toBe('1.2M')
  })
})

describe('DistillationUpgradeBanner', () => {
  it('stays hidden when has_legacy_upgrades is false and nothing is queued', async () => {
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(
      makeUpgradeStatus({
        has_legacy_upgrades: false,
        legacy_material_count: 0,
        legacy_item_count: 0,
        queued_or_running_count: 0,
      }),
    )

    renderWithQuery(<DistillationUpgradeBanner />)
    await flushUi()

    expect(host.textContent).toBe('')
    expect(host.querySelector('[role="region"]')).toBeNull()
  })

  it('renders concise upgrade summary, estimated tokens, protected edits note, and triggers upgrade on click', async () => {
    const status = makeUpgradeStatus()
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(status)
    apiMocks.triggerLegacyDistillationUpgrade.mockResolvedValue({
      status: 'queued',
      queued_jobs: 11,
      material_count: 3,
      folder_count: 0,
      skipped_human_confirmed: 2,
      estimated_total_tokens: 18400,
    })
    const toastSpy = vi.spyOn(toast, 'info').mockImplementation(() => 'toast-id')

    const qc = renderWithQuery(<DistillationUpgradeBanner />)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')
    await flushUi()

    expect(host.textContent).toContain('蒸馏机制已升级')
    expect(host.textContent).toContain('3 份旧版资料')
    expect(host.textContent).toContain('2 处手动修改将保留')
    expect(host.textContent).toContain('预估约 1.8 万 Token')

    const tokenPill = host.querySelector('[title*="输入约"]')
    expect(tokenPill?.getAttribute('title')).toBe('输入约 1.4 万 · 输出约 4.2k，按字符估算')

    const upgradeBtn = Array.from(host.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('一键全部重蒸'),
    )
    expect(upgradeBtn).toBeTruthy()

    await act(async () => {
      upgradeBtn!.click()
      await Promise.resolve()
    })
    await flushUi()

    expect(apiMocks.triggerLegacyDistillationUpgrade).toHaveBeenCalledTimes(1)
    expect(apiMocks.triggerLegacyDistillationUpgrade).toHaveBeenCalledWith()
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['distillation'] })
    expect(toastSpy).toHaveBeenCalledWith('已加入后台重蒸队列，手动修改的内容会自动保留')
  })

  it('omits the protected manual-edit note when protected_human_confirmed_count is 0', async () => {
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(
      makeUpgradeStatus({ protected_human_confirmed_count: 0 }),
    )

    renderWithQuery(<DistillationUpgradeBanner />)
    await flushUi()

    expect(host.textContent).toContain('蒸馏机制已升级')
    expect(host.textContent).not.toContain('手动修改将保留')
  })

  it('hides banner on dismiss click and remembers dismissal in sessionStorage', async () => {
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(makeUpgradeStatus())

    renderWithQuery(<DistillationUpgradeBanner />)
    await flushUi()

    const dismissBtn = host.querySelector<HTMLButtonElement>('button[aria-label="暂不提示蒸馏升级"]')
    expect(dismissBtn).toBeTruthy()

    act(() => {
      dismissBtn!.click()
    })

    expect(host.querySelector('[role="region"]')).toBeNull()
    expect(sessionStorage.getItem('maieutor:dismiss-distill-upgrade:v2')).toBe('1')
  })
})

describe('BookDistillationBar upgrade notice', () => {
  it('shows per-material upgrade strip with token estimate and triggers upgrade with materialId', async () => {
    apiMocks.triggerLegacyDistillationUpgrade.mockResolvedValue({
      status: 'queued',
      queued_jobs: 4,
      material_count: 1,
      folder_count: 0,
      skipped_human_confirmed: 1,
      estimated_total_tokens: 4200,
    })
    const toastSpy = vi.spyOn(toast, 'info').mockImplementation(() => 'toast-id')

    renderWithQuery(<BookDistillationBar materialId={42} data={makeMaterialOverview()} />)
    await flushUi()

    expect(host.textContent).toContain('发现新版蒸馏引擎')
    expect(host.textContent).toContain('预估约 4.2k Token')
    expect(host.textContent).toContain('1 处手动修改将保留')

    const btn = Array.from(host.querySelectorAll('button')).find(el =>
      el.textContent?.includes('升级此资料'),
    )
    expect(btn).toBeTruthy()

    await act(async () => {
      btn!.click()
      await Promise.resolve()
    })
    await flushUi()

    expect(apiMocks.triggerLegacyDistillationUpgrade).toHaveBeenCalledTimes(1)
    expect(apiMocks.triggerLegacyDistillationUpgrade).toHaveBeenCalledWith(42)
    expect(toastSpy).toHaveBeenCalledWith('已加入后台重蒸队列，手动修改的内容会自动保留')
  })

  it('shows subtle upgrade pill when collapsibleByDefault is collapsed and expands to full strip', async () => {
    renderWithQuery(
      <BookDistillationBar
        materialId={42}
        data={makeMaterialOverview()}
        collapsibleByDefault
      />,
    )
    await flushUi()

    const toggleBtn = host.querySelector<HTMLButtonElement>('button[aria-expanded="false"]')
    expect(toggleBtn).toBeTruthy()
    expect(toggleBtn?.textContent).toContain('可升级')
    expect(host.textContent).not.toContain('升级此资料')

    act(() => {
      toggleBtn!.click()
    })

    expect(host.textContent).toContain('发现新版蒸馏引擎')
    expect(host.textContent).toContain('升级此资料')
  })

  it('hides per-material upgrade strip while distillation is running, queued, or disabled', async () => {
    for (const status of ['running', 'queued', 'disabled'] as const) {
      const overview = makeMaterialOverview()
      overview.progress!.book.status = status
      renderWithQuery(<BookDistillationBar materialId={42} data={overview} />)
      await flushUi()

      expect(host.textContent).not.toContain('升级此资料')
      expect(host.textContent).not.toContain('发现新版蒸馏引擎')
    }
  })
})
