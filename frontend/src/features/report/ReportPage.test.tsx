import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { EDAReport } from '../../services/analyticsApi'
import type { UserProfile } from '../../services/profileApi'
import { TooltipProvider } from '../../ui'
import { ReportPage, deriveBestHours } from './ReportPage'

const apiMocks = vi.hoisted(() => ({
  getEdaReport: vi.fn(),
  getNorthStarMetrics: vi.fn().mockResolvedValue(null),
  getDailyIntervention: vi.fn().mockResolvedValue(null),
  generateDailyIntervention: vi.fn().mockResolvedValue(null),
  getProfile: vi.fn(),
  getUnderstanding: vi.fn().mockResolvedValue({
    preferences: { analysis_enabled: false, graph_enabled: false, consume_enabled: false },
    capabilities: { graphiti_episodes: false },
    evidence_count: 0,
    hypotheses: [],
    jobs: [],
  }),
  reviewUnderstanding: vi.fn(),
}))

vi.mock('../../app/shell/shellStore', () => ({ usePageChrome: () => undefined }))
vi.mock('../../services/analyticsApi', () => ({
  getEdaReport: apiMocks.getEdaReport,
  getNorthStarMetrics: apiMocks.getNorthStarMetrics,
}))
vi.mock('../../services/interventionApi', () => ({
  getDailyIntervention: apiMocks.getDailyIntervention,
  generateDailyIntervention: apiMocks.generateDailyIntervention,
}))
vi.mock('../../services/profileApi', () => ({
  getProfile: apiMocks.getProfile,
  refreshProfile: vi.fn().mockResolvedValue(null),
}))
vi.mock('../../services/understandingApi', () => ({
  getUnderstanding: apiMocks.getUnderstanding,
  reviewUnderstanding: apiMocks.reviewUnderstanding,
}))

const sampleReport: EDAReport = {
  period_days: 30,
  start_date: '2026-10-30',
  end_date: '2026-11-29',
  summary: {
    total_minutes: 150,
    avg_daily_minutes: 50,
    pomodoro_count: 6,
    completion_rate: 83.3,
    active_days: 3,
    total_tasks: 4,
    completed_tasks: 3,
    pending_tasks: 1,
    peak_hour: 21,
    stop_reason_counts: { completed: 5, interrupted: 1 },
  },
  daily_points: [
    { date: '2026-11-27', study_minutes: 50, pomodoro_count: 2, completion_rate: 100, rolling7_minutes: 50 },
    { date: '2026-11-28', study_minutes: 50, pomodoro_count: 2, completion_rate: 100, rolling7_minutes: 50 },
    { date: '2026-11-29', study_minutes: 50, pomodoro_count: 2, completion_rate: 50, rolling7_minutes: 50 },
  ],
  insights: [],
  recommendations: [],
  profile: { profile_type: 'balanced', confidence: null, best_study_window: '暂不推断', evidence: [] },
  chart_analysis: [],
  charts: {
    daily_trend: [],
    hourly_distribution: [
      { hour: 20, sessions: 3, minutes: 75, completion_rate: 100, avg_duration: 25 },
      { hour: 21, sessions: 3, minutes: 75, completion_rate: 67, avg_duration: 25 },
    ],
    weekday_distribution: [],
    hour_week_heatmap: {
      hours: Array.from({ length: 24 }, (_, i) => i),
      weekdays: ['周一', '周二', '周三', '周四', '周五', '周六', '周日'],
      points: [
        [20, 0, 50],
        [21, 1, 75],
      ],
    },
    stop_reason_distribution: [],
    duration_bucket_distribution: [{ bucket: '20-29m', count: 6 }],
    completion_funnel: [],
  },
  markdown: '# report',
}

describe('deriveBestHours', () => {
  it('parses profile.optimal_hours via windowHours when available', () => {
    const hours = deriveBestHours(sampleReport, { optimal_hours: '20:00-22:00' })
    expect([...hours]).toEqual([20, 21])
  })

  it('falls back to report.summary.peak_hour when optimal_hours is missing or unparseable', () => {
    const hours = deriveBestHours(sampleReport, { optimal_hours: null })
    expect([...hours]).toEqual([21])
    expect(deriveBestHours({ ...sampleReport, summary: { ...sampleReport.summary, peak_hour: null } }, { optimal_hours: '暂不推断' }).size).toBe(0)
  })
})

describe('ReportPage heatmap peak window integration', () => {
  let host: HTMLDivElement
  let root: Root
  let client: QueryClient
  let scrollIntoViewDescriptor: PropertyDescriptor | undefined

  beforeEach(() => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
      callback(0)
      return 1
    })
    scrollIntoViewDescriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollIntoView')
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: vi.fn() })
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
    vi.stubGlobal('matchMedia', vi.fn(() => ({
      matches: false,
      media: '',
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => true,
    })))
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    host = document.createElement('div')
    document.body.append(host)
    root = createRoot(host)
    apiMocks.getEdaReport.mockResolvedValue(sampleReport)
    apiMocks.getProfile.mockResolvedValue({ optimal_hours: '20:00-22:00' } as UserProfile)
  })

  afterEach(() => {
    act(() => root.unmount())
    host.remove()
    client.clear()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    if (scrollIntoViewDescriptor) Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', scrollIntoViewDescriptor)
    else Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView')
    vi.clearAllMocks()
  })

  it('renders the heatmap peak-hour strip and legend from profile optimal_hours', async () => {
    await act(async () => {
      root.render(
        <QueryClientProvider client={client}>
          <MemoryRouter initialEntries={['/report#profile']}>
            <TooltipProvider>
              <ReportPage />
            </TooltipProvider>
          </MemoryRouter>
        </QueryClientProvider>,
      )
    })
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 20))
    })

    const activeWindowTicks = host.querySelectorAll('[class*="window"] i[data-on="true"]')
    expect(activeWindowTicks).toHaveLength(2)
    expect(host.textContent).toContain('结束记录最多的时段')
  })
})
