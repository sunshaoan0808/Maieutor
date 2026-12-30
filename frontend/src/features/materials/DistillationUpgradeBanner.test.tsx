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
  DistillationTogglePill,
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
  getDistillationSettings: vi.fn(),
  updateDistillationSettings: vi.fn(),
}))

vi.mock('../../services/aiSettingsApi', async original => ({
  ...(await original<object>()),
  getDistillationSettings: (...args: unknown[]) => apiMocks.getDistillationSettings(...args),
  updateDistillationSettings: (...args: unknown[]) => apiMocks.updateDistillationSettings(...args),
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
  apiMocks.getDistillationSettings.mockReset()
  apiMocks.updateDistillationSettings.mockReset()
  apiMocks.getDistillationSettings.mockResolvedValue({
    concurrency: null,
    effective_concurrency: 5,
    is_local_provider: false,
    default_cloud: 5,
    default_local: 1,
    min: 1,
    max: 10,
  })
  apiMocks.updateDistillationSettings.mockImplementation(async (val: number | null) => ({
    concurrency: val,
    effective_concurrency: val ?? 5,
    is_local_provider: false,
    default_cloud: 5,
    default_local: 1,
    min: 1,
    max: 10,
  }))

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
        is_upgrading: false,
        recently_completed_count: 0,
      }),
    )

    renderWithQuery(<DistillationUpgradeBanner />)
    await flushUi()

    expect(host.textContent).toBe('')
    expect(host.querySelector('[role="region"]')).toBeNull()
  })

  it('renders header pill in library top bar, opens portal glass popover with breakdown, and triggers upgrade', async () => {
    const status = makeUpgradeStatus()
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(status)
    apiMocks.triggerLegacyDistillationUpgrade.mockResolvedValue({
      status: 'queued',
      queued_jobs: 11,
      already_queued_jobs: 0,
      material_count: 3,
      folder_count: 0,
      skipped_human_confirmed: 2,
      estimated_total_tokens: 18400,
    })
    const toastSpy = vi.spyOn(toast, 'info').mockImplementation(() => 'toast-id')

    const qc = renderWithQuery(<DistillationUpgradeBanner />)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')
    await flushUi()

    // Compact pill lives right in the 资料库 header row without taking extra layout height
    const pillBtn = host.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')
    expect(pillBtn).toBeTruthy()
    expect(pillBtn?.textContent).toContain('升级 3')
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()

    // Clicking opens floating Liquid Glass Popover via document.body portal
    act(() => {
      pillBtn!.click()
    })

    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog).toBeTruthy()
    expect(dialog?.textContent).toContain('蒸馏引擎升级')
    expect(dialog?.textContent).toContain('3 份旧版资料')
    expect(dialog?.textContent).toContain('约 1.8 万 Token')
    expect(dialog?.textContent).toContain('2 处手动修改将保留')

    const tokenCell = dialog?.querySelector('[title*="输入约"]')
    expect(tokenCell?.getAttribute('title')).toBe('输入约 1.4 万 · 输出约 4.2k，按字符估算')

    const upgradeBtn = Array.from(dialog!.querySelectorAll('button')).find(btn =>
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

  it('omits the protected manual-edit note in popover when protected_human_confirmed_count is 0', async () => {
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(
      makeUpgradeStatus({ protected_human_confirmed_count: 0 }),
    )

    renderWithQuery(<DistillationUpgradeBanner />)
    await flushUi()

    const pillBtn = host.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')
    act(() => {
      pillBtn!.click()
    })

    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog?.textContent).toContain('蒸馏引擎升级')
    expect(dialog?.textContent).not.toContain('手动修改将保留')
  })

  it('hides idle header pill on dismiss click in popover and remembers dismissal in sessionStorage', async () => {
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(makeUpgradeStatus())

    renderWithQuery(<DistillationUpgradeBanner />)
    await flushUi()

    const pillBtn = host.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')
    act(() => {
      pillBtn!.click()
    })

    const dialog = document.body.querySelector('[role="dialog"]')
    const dismissBtn = Array.from(dialog!.querySelectorAll('button')).find(btn =>
      btn.textContent?.trim() === '暂不提示',
    )
    expect(dismissBtn).toBeTruthy()

    act(() => {
      dismissBtn!.click()
    })

    expect(host.querySelector('button[aria-haspopup="dialog"]')).toBeNull()
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
    expect(sessionStorage.getItem('maieutor:dismiss-distill-upgrade:v2')).toBe('1')
  })

  it('shows count-based total progress pill in header while upgrading and full wave progress bar inside popover', async () => {
    sessionStorage.setItem('maieutor:dismiss-distill-upgrade:v2', '1')
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(
      makeUpgradeStatus({
        is_upgrading: true,
        queued_or_running_count: 7,
        running_count: 1,
        queued_count: 6,
        upgrade_total_jobs: 10,
        upgrade_completed_jobs: 3,
        upgrade_percent: 35,
        current_upgrading_titles: ['深入理解agent / 02-上下文工程.md'],
      }),
    )

    renderWithQuery(<DistillationUpgradeBanner />)
    await flushUi()

    // Compact header pill shows count (总 3/10) instead of a competing percentage bar
    const pillBtn = host.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')
    expect(pillBtn).toBeTruthy()
    expect(pillBtn?.textContent).toContain('总 3/10')
    expect(host.querySelector('[role="progressbar"]')).toBeNull()

    // Clicking pill opens portal popover with labeled 全库升级总进度 bar & locked button
    act(() => {
      pillBtn!.click()
    })

    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog?.textContent).toContain('全库升级总进度')
    expect(dialog?.textContent).toContain('已完成 3 / 10 项')
    expect(dialog?.textContent).toContain('进行中 1 · 排队 6')
    expect(dialog?.textContent).toContain('02-上下文工程')
    const bar = dialog?.querySelector('[role="progressbar"]')
    expect(bar?.getAttribute('aria-valuenow')).toBe('35')
    const lockedBtn = Array.from(dialog!.querySelectorAll('button')).find(btn =>
      btn.textContent?.includes('升级进行中 35%'),
    )
    expect(lockedBtn?.disabled).toBe(true)
  })

  it('stays hidden after completion when no legacy upgrades remain', async () => {
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(
      makeUpgradeStatus({
        has_legacy_upgrades: false,
        legacy_material_count: 0,
        legacy_item_count: 0,
        queued_or_running_count: 0,
        is_upgrading: false,
        recently_completed_count: 5,
      }),
    )

    renderWithQuery(<DistillationUpgradeBanner />)
    await flushUi()

    expect(host.textContent).toBe('')
    expect(host.querySelector('button[aria-haspopup="dialog"]')).toBeNull()
  })
})

describe('BookDistillationBar upgrade notice', () => {
  it('shows per-material upgrade strip, locks immediately to prevent duplicate clicks, and triggers once', async () => {
    let resolveUpgrade!: (value: unknown) => void
    apiMocks.triggerLegacyDistillationUpgrade.mockImplementation(
      () =>
        new Promise(resolve => {
          resolveUpgrade = resolve
        }),
    )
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

    // Click while request is still in-flight: button immediately disappears and swaps to locked strip
    await act(async () => {
      btn!.click()
      await Promise.resolve()
    })

    expect(apiMocks.triggerLegacyDistillationUpgrade).toHaveBeenCalledTimes(1)
    expect(apiMocks.triggerLegacyDistillationUpgrade).toHaveBeenCalledWith(42)
    expect(host.textContent).toContain('正在加入后台升级队列…')
    expect(host.textContent).toContain('升级排队中')
    expect(host.textContent).not.toContain('升级此资料')

    await act(async () => {
      resolveUpgrade({
        status: 'queued',
        queued_jobs: 4,
        already_queued_jobs: 0,
        material_count: 1,
        folder_count: 0,
        skipped_human_confirmed: 1,
        estimated_total_tokens: 4200,
      })
      await Promise.resolve()
    })
    await flushUi()

    expect(toastSpy).toHaveBeenCalledWith('已加入后台重蒸队列，手动修改的内容会自动保留')
  })

  it('shows calm dedup toast when material is already queued on backend', async () => {
    apiMocks.triggerLegacyDistillationUpgrade.mockResolvedValue({
      status: 'up_to_date',
      queued_jobs: 0,
      already_queued_jobs: 1,
      material_count: 1,
      folder_count: 0,
      skipped_human_confirmed: 0,
      estimated_total_tokens: 4200,
    })
    const toastSpy = vi.spyOn(toast, 'info').mockImplementation(() => 'toast-id')

    renderWithQuery(<BookDistillationBar materialId={42} data={makeMaterialOverview()} />)
    await flushUi()

    const btn = Array.from(host.querySelectorAll('button')).find(el =>
      el.textContent?.includes('升级此资料'),
    )
    await act(async () => {
      btn!.click()
      await Promise.resolve()
    })
    await flushUi()

    expect(toastSpy).toHaveBeenCalledWith('该资料已在后台升级队列中，无需重复点击')
  })

  it('shows live upgrade badge and progress in BookDistillationBar & DistillationTogglePill', async () => {
    const queuedOverview = makeMaterialOverview()
    queuedOverview.progress!.is_active = true
    queuedOverview.progress!.book.status = 'queued'
    queuedOverview.progress!.book.percent = 20
    queuedOverview.progress!.book.is_upgrading = true
    queuedOverview.progress!.book.queue_position = 2
    queuedOverview.progress!.book.label = '已进入升级队列（前方还有 2 项）'
    queuedOverview.upgrade_info!.is_upgrading = true

    renderWithQuery(
      <div>
        <DistillationTogglePill materialId={42} data={queuedOverview} expanded={false} onToggle={() => {}} />
        <BookDistillationBar materialId={42} data={queuedOverview} />
      </div>,
    )
    await flushUi()

    expect(host.textContent).toContain('升级排队中')
    expect(host.textContent).toContain('已进入升级队列（前方还有 2 项）')
    expect(host.textContent).not.toContain('可升级')
    expect(host.textContent).not.toContain('升级此资料')

    const runningOverview = makeMaterialOverview()
    runningOverview.progress!.is_active = true
    runningOverview.progress!.book.status = 'running'
    runningOverview.progress!.book.percent = 55
    runningOverview.progress!.book.is_upgrading = true
    runningOverview.progress!.book.label = '正在升级整篇蒸馏…'
    runningOverview.upgrade_info!.is_upgrading = true

    renderWithQuery(
      <div>
        <DistillationTogglePill materialId={42} data={runningOverview} expanded={false} onToggle={() => {}} />
        <BookDistillationBar materialId={42} data={runningOverview} />
      </div>,
    )
    await flushUi()

    expect(host.textContent).toContain('升级中 55%')
    expect(host.textContent).toContain('升级蒸馏中')
    expect(host.textContent).toContain('正在升级整篇蒸馏…')
    expect(host.textContent).not.toContain('可升级')
    expect(host.textContent).not.toContain('升级此资料')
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

  it('keeps active progress percentage monotonic across running->queued transitions and resets on cancel', async () => {
    const runningOv = makeMaterialOverview()
    runningOv.upgrade_info!.has_legacy_upgrade = false
    runningOv.upgrade_info!.is_upgrading = false
    runningOv.progress!.is_active = true
    runningOv.progress!.book.status = 'running'
    runningOv.progress!.book.distilled_chapters = 2
    runningOv.progress!.book.total_chapters = 7
    runningOv.progress!.book.percent = 29
    runningOv.progress!.book.is_upgrading = false
    runningOv.progress!.book.label = '正在蒸馏「案例 A」…（已完成 2/7 节）'

    renderWithQuery(
      <div>
        <DistillationTogglePill materialId={42} data={runningOv} expanded={false} onToggle={() => {}} />
        <BookDistillationBar materialId={42} data={runningOv} />
      </div>,
    )
    await flushUi()

    expect(host.textContent).toContain('蒸馏中 29%')
    expect(host.textContent).toContain('2/7 节 · 29%')
    expect(host.textContent).not.toContain('升级蒸馏中')

    // Even if a transient poll reports a lower active percent (26%), UI must never tick backwards
    const queuedOv = makeMaterialOverview()
    queuedOv.upgrade_info!.has_legacy_upgrade = false
    queuedOv.upgrade_info!.is_upgrading = false
    queuedOv.progress!.is_active = true
    queuedOv.progress!.book.status = 'queued'
    queuedOv.progress!.book.distilled_chapters = 2
    queuedOv.progress!.book.total_chapters = 7
    queuedOv.progress!.book.percent = 26
    queuedOv.progress!.book.is_upgrading = false
    queuedOv.progress!.book.label = '后台蒸馏排队中（已完成 2/7 节 · 队列 5 节）'

    renderWithQuery(
      <div>
        <DistillationTogglePill materialId={42} data={queuedOv} expanded={false} onToggle={() => {}} />
        <BookDistillationBar materialId={42} data={queuedOv} />
      </div>,
    )
    await flushUi()

    expect(host.textContent).toContain('排队中 29%')
    expect(host.textContent).toContain('2/7 节 · 29%')
    expect(host.textContent).not.toContain('26%')

    // Terminating via cancel resets the high-water mark cleanly to 0%
    const cancelledOv = makeMaterialOverview()
    cancelledOv.upgrade_info!.has_legacy_upgrade = false
    cancelledOv.upgrade_info!.is_upgrading = false
    cancelledOv.progress!.is_active = false
    cancelledOv.progress!.book.status = 'cancelled'
    cancelledOv.progress!.book.distilled_chapters = 0
    cancelledOv.progress!.book.total_chapters = 7
    cancelledOv.progress!.book.percent = 0

    renderWithQuery(
      <div>
        <DistillationTogglePill materialId={42} data={cancelledOv} expanded={false} onToggle={() => {}} />
        <BookDistillationBar materialId={42} data={cancelledOv} />
      </div>,
    )
    await flushUi()

    expect(host.textContent).toContain('0/7 节 · 0%')
  })

  it('shows immediate retry button when queued distillation is paused in deferred cooldown', async () => {
    const deferredOv = makeMaterialOverview()
    deferredOv.upgrade_info!.has_legacy_upgrade = false
    deferredOv.upgrade_info!.is_upgrading = false
    deferredOv.progress!.is_active = true
    deferredOv.progress!.book.status = 'queued'
    deferredOv.progress!.book.distilled_chapters = 2
    deferredOv.progress!.book.total_chapters = 7
    deferredOv.progress!.book.percent = 26
    deferredOv.progress!.book.can_trigger = true
    deferredOv.progress!.book.deferred_reason = 'backoff'
    deferredOv.progress!.book.label = '后台蒸馏暂停冷却中（已完成 2/7 节 · 约 12 分钟后自动续跑）'
    deferredOv.progress!.book.detail = 'AI 接口连续报错已触发短暂保护冷却，可等待自动重试或点击「立即重试」'

    renderWithQuery(<BookDistillationBar materialId={42} data={deferredOv} />)
    await flushUi()

    expect(host.textContent).toContain('暂停冷却中')
    expect(host.textContent).toContain('立即重试')
    expect(host.textContent).toContain('取消')
  })

  it('auto-pops draggable 1-10 concurrency slider during active distillation and saves changes', async () => {
    const runningOv = makeMaterialOverview()
    runningOv.upgrade_info!.has_legacy_upgrade = false
    runningOv.upgrade_info!.is_upgrading = false
    runningOv.progress!.is_active = true
    runningOv.progress!.book.status = 'running'
    runningOv.progress!.book.distilled_chapters = 2
    runningOv.progress!.book.total_chapters = 7
    runningOv.progress!.book.percent = 26

    renderWithQuery(<BookDistillationBar materialId={42} data={runningOv} />)
    await flushUi()

    const slider = host.querySelector<HTMLInputElement>('input[type="range"][aria-label="蒸馏并发数"]')
    expect(slider).toBeTruthy()
    expect(slider?.min).toBe('1')
    expect(slider?.max).toBe('10')
    expect(slider?.value).toBe('5')
    expect(host.textContent).toContain('5 并发')

    // Clicking the max stop (10) persists 10 concurrency immediately
    const maxStopBtn = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.trim() === '10')
    expect(maxStopBtn).toBeTruthy()
    await act(async () => {
      maxStopBtn!.click()
      await Promise.resolve()
    })
    await flushUi()

    expect(apiMocks.updateDistillationSettings).toHaveBeenCalledWith(10)
    expect(host.textContent).toContain('10 并发')
    expect(host.textContent).toContain('高速')

    // Collapsing the tray hides the slider while keeping the header toggle pill visible
    const closeBtn = host.querySelector<HTMLButtonElement>('button[aria-label="收起并发调节条"]')
    expect(closeBtn).toBeTruthy()
    act(() => {
      closeBtn!.click()
    })
    expect(host.querySelector('input[type="range"][aria-label="蒸馏并发数"]')).toBeNull()
    expect(host.textContent).toContain('并发 10')

    // Completed materials do not pop out the active concurrency tray
    const doneOv = makeMaterialOverview()
    doneOv.progress!.is_active = false
    doneOv.progress!.book.status = 'completed'
    renderWithQuery(<BookDistillationBar materialId={42} data={doneOv} />)
    await flushUi()
    expect(host.querySelector('input[type="range"][aria-label="蒸馏并发数"]')).toBeNull()
  })

  it('surfaces last upgrade failure reason inside popover instead of silently resetting', async () => {
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(
      makeUpgradeStatus({
        legacy_material_count: 1,
        legacy_item_count: 1,
        recent_failed_count: 1,
        last_failure_reason: '模型响应超时（超长文档已启用自动分段并行，请点击重试）',
      }),
    )

    renderWithQuery(<DistillationUpgradeBanner variant="header-pill" />)
    await flushUi()

    const trigger = host.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')
    expect(trigger).toBeTruthy()
    act(() => {
      trigger!.click()
    })

    const popover = document.body.querySelector('[role="dialog"]')
    expect(popover?.textContent).toContain('上次升级未成功')
    expect(popover?.textContent).toContain('模型响应超时')
  })

  it('renders non-shrinking batch distillation pill (蒸馏 13/28) and slider for ordinary bulk uploads', async () => {
    apiMocks.getDistillationUpgradeStatus.mockResolvedValue(
      makeUpgradeStatus({
        has_legacy_upgrades: false,
        is_upgrading: false,
        legacy_material_count: 0,
        legacy_item_count: 0,
        queued_or_running_count: 0,
        materials: [],
        batch_progress: {
          is_active: true,
          running_count: 5,
          queued_count: 10,
          completed_jobs: 13,
          failed_jobs: 0,
          total_jobs: 28,
          percent: 46,
          current_titles: ['深入理解agent / 讲义A.pdf', '深入理解agent / 讲义B.pdf'],
        },
      }),
    )

    renderWithQuery(<DistillationUpgradeBanner variant="header-pill" />)
    await flushUi()

    const trigger = host.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')
    expect(trigger).toBeTruthy()
    expect(trigger?.textContent).toContain('蒸馏 13/28')
    expect(trigger?.textContent).not.toContain('升级')

    act(() => {
      trigger!.click()
    })
    await flushUi()

    const popover = document.body.querySelector('[role="dialog"]')
    expect(popover).toBeTruthy()
    expect(popover?.textContent).toContain('后台蒸馏总进度')
    expect(popover?.textContent).toContain('已完成 13 / 28 项')
    expect(popover?.textContent).toContain('13/28')
    expect(popover?.textContent).toContain('进行中 5 · 排队 10')
    expect(popover?.textContent).toContain('讲义A')
    expect(popover?.textContent).toContain('蒸馏进行中 46%')
    const slider = popover?.querySelector<HTMLInputElement>('input[type="range"][aria-label="蒸馏并发数"]')
    expect(slider).toBeTruthy()
  })
})
