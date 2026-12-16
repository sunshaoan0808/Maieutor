import { useEffect, useState } from 'react'

/**
 * Flip to true only after `ready` is true, two animation frames have been
 * painted, and a short settle delay has elapsed. Use this to keep secondary,
 * below-the-fold reads from competing with the handful of queries that decide
 * the first meaningful view.
 */
export function useAfterPaint(ready: boolean, delayMs = 80): boolean {
  const [done, setDone] = useState(false)

  useEffect(() => {
    if (!ready || done) return
    let frameA = 0
    let frameB = 0
    let timer = 0

    const finish = () => {
      timer = window.setTimeout(() => setDone(true), delayMs)
    }

    if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
      frameA = window.requestAnimationFrame(() => {
        frameB = window.requestAnimationFrame(finish)
      })
    } else {
      finish()
    }

    return () => {
      if (frameA) window.cancelAnimationFrame(frameA)
      if (frameB) window.cancelAnimationFrame(frameB)
      if (timer) window.clearTimeout(timer)
    }
  }, [ready, done, delayMs])

  return done
}
