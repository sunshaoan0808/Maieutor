import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReadingStats } from '../../services/readingStatsApi'
import { ReadingStatsCard } from './ReadingStatsCard'

const readingStatsApi = vi.hoisted(() => ({
  fetchReadingStats: vi.fn(),
  sendReadingHeartbeat: vi.fn(),
}))
vi.mock('../../services/readingStatsApi', () => readingStatsApi)

let host: HTMLDivElement
let root: Root | null = null

function stats(overrides: Partial<ReadingStats> = {}): ReadingStats {
  return {
    days: 30,
    time_zone: 'Asia/Shanghai',
    today_seconds: 720,
    window_seconds: 3_600,
    streak_days: 5,
    peak_hour: 9,
    hourly: Array.from({ length: 24 }, (_, hour) => (hour === 9 ? 1_800 : 0)),
    daily: [],
    ...overrides,
  }
}

async function show() {
  root = createRoot(host)
  await act(async () => {
    root!.render(<ReadingStatsCard />)
  })
  await act(async () => {
    await Promise.resolve()
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  readingStatsApi.fetchReadingStats.mockReset().mockResolvedValue(stats())
  host = document.createElement('div')
  document.body.append(host)
})

afterEach(async () => {
  if (root) {
    await act(async () => {
      root!.unmount()
      root = null
    })
  }
  host.remove()
  vi.restoreAllMocks()
})

describe('ReadingStatsCard', () => {
  it('renders today, window, streak, peak hour and 24 hourly bars', async () => {
    await show()

    const text = host.textContent ?? ''
    expect(text).toContain('今日阅读')
    expect(text).toContain('12 分钟')
    expect(text).toContain('1 小时')
    expect(text).toContain('连续天数')
    expect(text).toContain('5 天')
    expect(text).toContain('09:00')
    expect(host.querySelectorAll('[data-testid="reading-hourly-bar"]')).toHaveLength(24)
  })

  it('degrades gracefully with empty data', async () => {
    readingStatsApi.fetchReadingStats.mockResolvedValue(stats({
      today_seconds: 0,
      window_seconds: 0,
      streak_days: 0,
      peak_hour: null,
      hourly: [],
    }))
    await show()

    const text = host.textContent ?? ''
    expect(text).toContain('0 秒')
    expect(text).toContain('—')
    expect(host.querySelectorAll('[data-testid="reading-hourly-bar"]')).toHaveLength(24)
  })

  it('renders nothing when the request fails', async () => {
    readingStatsApi.fetchReadingStats.mockRejectedValue(new Error('offline'))
    await show()

    expect(host.querySelector('[data-testid="reading-stats-card"]')).toBeNull()
    expect(host.textContent).toBe('')
  })
})
