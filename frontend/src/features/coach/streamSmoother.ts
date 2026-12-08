/**
 * Adaptive requestAnimationFrame text smoother for LLM streaming output.
 *
 * Upstream providers and relays often emit bursts of 40-200 characters followed
 * by short pauses. Instead of slamming each burst straight into ReactMarkdown,
 * this smoother drips buffered characters smoothly every animation frame while
 * dynamically accelerating when backlog grows so display never falls far behind.
 */
export interface StreamTextSmoother {
  push: (chunk: string) => void
  flush: () => void
  reset: () => void
}

export interface StreamTextSmootherOptions {
  onEmit: (delta: string) => void
  /** Bypass smoothing (e.g. reduced motion or test environments without rAF). */
  immediate?: boolean
}

function shouldBypassSmoothing(): boolean {
  if (typeof window === 'undefined' || typeof window.requestAnimationFrame !== 'function') {
    return true
  }
  if (typeof navigator !== 'undefined' && /jsdom|happy-dom/i.test(navigator.userAgent)) {
    return true
  }
  if (typeof window.matchMedia === 'function') {
    try {
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return true
    } catch {
      /* ignore matchMedia errors */
    }
  }
  return false
}

/**
 * Pick how many UTF-16 code units to release this frame without splitting a
 * surrogate pair (emoji / rare CJK). Scales smoothly with backlog size and
 * elapsed frame delta so 60Hz and 120Hz displays feel equally fluid.
 */
export function computeReleaseLength(buffer: string, dtMs: number): number {
  const len = buffer.length
  if (len === 0) return 0
  // Normalize against a 16.67ms (60fps) frame, clamped to avoid huge jumps after tab switch.
  const frameScale = Math.max(0.4, Math.min(3.0, dtMs / 16.67))

  let chars: number
  if (len <= 6) {
    chars = Math.max(1, Math.round(1.5 * frameScale))
  } else if (len <= 32) {
    chars = Math.max(2, Math.round((2 + len * 0.14) * frameScale))
  } else if (len <= 120) {
    chars = Math.max(4, Math.round((4 + len * 0.18) * frameScale))
  } else {
    chars = Math.max(10, Math.round(len * 0.24 * frameScale))
  }

  let take = Math.min(len, chars)
  // Avoid splitting a UTF-16 surrogate pair.
  if (take < len) {
    const code = buffer.charCodeAt(take - 1)
    if (code >= 0xd800 && code <= 0xdbff) {
      take += 1
    }
  }
  return take
}

export function createStreamTextSmoother(options: StreamTextSmootherOptions): StreamTextSmoother {
  const { onEmit } = options
  const immediate = options.immediate ?? shouldBypassSmoothing()

  let buffer = ''
  let rafId: number | null = null
  let lastTs = 0

  const cancelFrame = () => {
    if (rafId !== null && typeof window !== 'undefined' && typeof window.cancelAnimationFrame === 'function') {
      window.cancelAnimationFrame(rafId)
    }
    rafId = null
  }

  const step = (ts: number) => {
    rafId = null
    if (!buffer) {
      lastTs = 0
      return
    }
    const dt = lastTs > 0 ? Math.max(4, ts - lastTs) : 16.67
    lastTs = ts

    const take = computeReleaseLength(buffer, dt)
    if (take > 0) {
      const delta = buffer.slice(0, take)
      buffer = buffer.slice(take)
      onEmit(delta)
    }

    if (buffer) {
      rafId = window.requestAnimationFrame(step)
    } else {
      lastTs = 0
    }
  }

  const schedule = () => {
    if (rafId !== null || !buffer) return
    rafId = window.requestAnimationFrame(step)
  }

  return {
    push(chunk: string) {
      if (!chunk) return
      if (immediate) {
        onEmit(chunk)
        return
      }
      buffer += chunk
      schedule()
    },
    flush() {
      cancelFrame()
      lastTs = 0
      if (!buffer) return
      const rest = buffer
      buffer = ''
      onEmit(rest)
    },
    reset() {
      cancelFrame()
      lastTs = 0
      buffer = ''
    },
  }
}
