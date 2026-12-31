import { useEffect } from 'react'
import { sendReadingHeartbeat, type ReadingMode } from '../../services/readingStatsApi'

const TICK_MS = 1_000
const REPORT_EVERY_SECONDS = 30

/**
 * Count active reading time in one-second ticks and report it in 30-second
 * batches. Hidden tabs and inactive readers never accumulate; leaving the page
 * flushes whatever is still pending so short sessions are not lost.
 */
export function useReadingHeartbeat(
  materialId: number | null | undefined,
  mode: ReadingMode,
  active: boolean,
): void {
  useEffect(() => {
    if (materialId == null || !Number.isFinite(materialId)) return

    let pending = 0
    let disposed = false

    const send = (seconds: number) => {
      const amount = Math.min(REPORT_EVERY_SECONDS, Math.max(0, Math.round(seconds)))
      if (disposed || amount < 1) return
      void sendReadingHeartbeat(materialId, amount, mode).catch(() => {
        console.debug('[reading-heartbeat] 心跳上报失败，已忽略')
      })
    }

    const flush = () => {
      const remaining = pending
      pending = 0
      send(remaining)
    }

    const timer = window.setInterval(() => {
      if (!active) return
      if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return
      pending += 1
      if (pending >= REPORT_EVERY_SECONDS) {
        const batch = pending
        pending = 0
        send(batch)
      }
    }, TICK_MS)

    const onVisibilityChange = () => {
      if (typeof document === 'undefined') return
      if (document.visibilityState !== 'visible') flush()
    }

    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibilityChange)
    }

    return () => {
      window.clearInterval(timer)
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', onVisibilityChange)
      }
      const remaining = pending
      pending = 0
      if (remaining >= 1) {
        // Keep this call alive across the unmount; failures stay silent.
        void sendReadingHeartbeat(materialId, Math.min(REPORT_EVERY_SECONDS, remaining), mode).catch(() => {
          console.debug('[reading-heartbeat] 心跳补报失败，已忽略')
        })
      }
      disposed = true
    }
  }, [materialId, mode, active])
}
