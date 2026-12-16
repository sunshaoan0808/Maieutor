import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useReadingHeartbeat } from './useReadingHeartbeat'
import type { ReadingMode } from '../../services/readingStatsApi'

const readingStatsApi = vi.hoisted(() => ({
  sendReadingHeartbeat: vi.fn(),
  fetchReadingStats: vi.fn(),
}))
vi.mock('../../services/readingStatsApi', () => readingStatsApi)

let host: HTMLDivElement
let root: Root | null = null

function Harness({
  materialId,
  mode,
  active,
}: {
  materialId: number | null | undefined
  mode: ReadingMode
  active: boolean
}) {
  useReadingHeartbeat(materialId, mode, active)
  return null
}

async function mount(props: {
  materialId: number | null | undefined
  mode: ReadingMode
  active: boolean
}) {
  root = createRoot(host)
  await act(async () => {
    root!.render(<Harness {...props} />)
  })
}

async function unmount() {
  if (!root) return
  await act(async () => {
    root!.unmount()
    root = null
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  readingStatsApi.sendReadingHeartbeat.mockReset().mockResolvedValue({
    material_id: 1,
    duration_seconds: 30,
    started_at: '2026-12-16T08:00:00Z',
    ended_at: '2026-12-16T08:00:30Z',
  })
  host = document.createElement('div')
  document.body.append(host)
  vi.useFakeTimers()
})

afterEach(async () => {
  await unmount()
  host.remove()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('useReadingHeartbeat', () => {
  it('reports the active seconds every 30 seconds', async () => {
    await mount({ materialId: 7, mode: 'text', active: true })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(29_000)
    })
    expect(readingStatsApi.sendReadingHeartbeat).not.toHaveBeenCalled()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000)
    })
    expect(readingStatsApi.sendReadingHeartbeat).toHaveBeenCalledWith(7, 30, 'text')
  })

  it('does not accumulate while the document is hidden and resumes when visible', async () => {
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
    await mount({ materialId: 3, mode: 'pdf', active: true })

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })
    expect(readingStatsApi.sendReadingHeartbeat).not.toHaveBeenCalled()

    visibility.mockReturnValue('visible')
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'))
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    expect(readingStatsApi.sendReadingHeartbeat).not.toHaveBeenCalled()

    await unmount()
    expect(readingStatsApi.sendReadingHeartbeat).toHaveBeenCalledWith(3, 10, 'pdf')
  })

  it('flushes the pending seconds on unmount', async () => {
    await mount({ materialId: 5, mode: 'epub', active: true })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(12_000)
    })

    await unmount()
    expect(readingStatsApi.sendReadingHeartbeat).toHaveBeenCalledTimes(1)
    expect(readingStatsApi.sendReadingHeartbeat).toHaveBeenCalledWith(5, 12, 'epub')
  })

  it('does not report anything while inactive', async () => {
    await mount({ materialId: 9, mode: 'text', active: false })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })
    await unmount()
    expect(readingStatsApi.sendReadingHeartbeat).not.toHaveBeenCalled()
  })

  it('swallows report failures without throwing', async () => {
    readingStatsApi.sendReadingHeartbeat.mockRejectedValue(new Error('offline'))
    const debug = vi.spyOn(console, 'debug').mockImplementation(() => {})

    await mount({ materialId: 11, mode: 'text', active: true })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000)
    })

    expect(readingStatsApi.sendReadingHeartbeat).toHaveBeenCalledWith(11, 30, 'text')
    expect(debug).toHaveBeenCalled()
  })
})
