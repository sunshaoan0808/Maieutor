/**
 * Adaptive velocity-paced requestAnimationFrame text smoother for LLM streaming.
 *
 * Unlike aggressive percentage-drain smoothers (which burn through a 120-char
 * burst in ~60ms and then stall dry waiting for the next network packet), this
 * engine maintains a gentle ~300ms sliding pacing horizon coupled with an EMA
 * upstream velocity estimator. Bursty packets glide out continuously at 60/120fps
 * without visual freezes or sudden paragraph dumps, and never split surrogate
 * pairs or doubled Markdown delimiters (`**`, `$$`, `~~`).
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
 * Pick how many UTF-16 code units to release this frame.
 * Targets a steady ~300ms drain horizon so a 100-char burst spreads smoothly
 * over ~18 frames rather than dumping in 4 frames and freezing, while softly
 * ramping up when large backlogs accumulate.
 */
export function computeReleaseLength(
  buffer: string,
  dtMs: number,
  emaCharsPerMs = 0,
): number {
  const len = buffer.length
  if (len === 0) return 0
  // Clamp elapsed frame delta so background tab switches don't dump huge walls.
  const clampedDt = Math.max(4, Math.min(50, dtMs))
  const frameScale = clampedDt / 16.67

  // Target continuous drain rate (chars/ms): blend backlog horizon with upstream EMA.
  const horizonMs = len > 480 ? 180 : len > 200 ? 240 : 320
  const backlogRate = len / horizonMs
  const blendedRate = emaCharsPerMs > 0
    ? Math.max(backlogRate, Math.min(emaCharsPerMs * 0.92, backlogRate * 1.45 + 0.035))
    : backlogRate

  // Soft per-frame floor & ceiling so low-backlog drips steadily and bursts never flash.
  const minPerFrame = len <= 12 ? 1 : len <= 48 ? 1.5 : 2.5
  const maxPerFrame = len > 600 ? 32 : len > 280 ? 16 : 9
  const rawChars = Math.max(minPerFrame * frameScale, Math.min(maxPerFrame * frameScale, blendedRate * clampedDt))
  let take = Math.min(len, Math.max(1, Math.round(rawChars)))

  // Avoid splitting a UTF-16 surrogate pair (emoji / rare CJK).
  if (take < len) {
    const code = buffer.charCodeAt(take - 1)
    if (code >= 0xd800 && code <= 0xdbff) {
      take += 1
    }
  }

  // Avoid pausing right between doubled inline Markdown delimiters (**, $$, ~~, ``).
  if (take < len) {
    const lastCh = buffer.charAt(take - 1)
    const nextCh = buffer.charAt(take)
    if ((lastCh === '*' || lastCh === '$' || lastCh === '~' || lastCh === '`') && nextCh === lastCh) {
      take = Math.min(len, take + 1)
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
  let lastPushTs = 0
  let emaCharsPerMs = 0

  const nowMs = () => (typeof performance !== 'undefined' && typeof performance.now === 'function' ? performance.now() : Date.now())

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

    const take = computeReleaseLength(buffer, dt, emaCharsPerMs)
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
      const t = nowMs()
      if (lastPushTs > 0) {
        const dt = Math.max(16, Math.min(1500, t - lastPushTs))
        const sampleRate = chunk.length / dt
        emaCharsPerMs = emaCharsPerMs > 0 ? emaCharsPerMs * 0.72 + sampleRate * 0.28 : sampleRate
      }
      lastPushTs = t
      buffer += chunk
      schedule()
    },
    flush() {
      cancelFrame()
      lastTs = 0
      lastPushTs = 0
      emaCharsPerMs = 0
      if (!buffer) return
      const rest = buffer
      buffer = ''
      onEmit(rest)
    },
    reset() {
      cancelFrame()
      lastTs = 0
      lastPushTs = 0
      emaCharsPerMs = 0
      buffer = ''
    },
  }
}
