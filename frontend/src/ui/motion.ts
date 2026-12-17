import { useCallback, useEffect, useRef, type RefObject } from 'react'

/** Returns true when the user or OS requests reduced motion. */
export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/** Returns true when timed exit/settle animations should be skipped (reduced motion or headless test DOM without WAAPI). */
export function skipTimedMotion(): boolean {
  return prefersReducedMotion() || typeof document === 'undefined' || typeof document.documentElement?.animate !== 'function'
}

/**
 * Subtle staggered entrance reveal for elements marked with `[data-reveal]`
 * inside `containerRef`. Uses the native Web Animations API (0 extra deps),
 * respects `prefers-reduced-motion: reduce`, and cleanly cancels on re-run /
 * unmount so fast interactions are never blocked.
 */
export function useSoftReveal(
  containerRef: RefObject<HTMLElement | null>,
  deps: readonly unknown[] = [],
  options?: { y?: number; duration?: number; stagger?: number },
) {
  const y = options?.y ?? 8
  const duration = options?.duration ?? 260
  const stagger = options?.stagger ?? 40

  useEffect(() => {
    const root = containerRef.current
    if (!root || prefersReducedMotion()) return
    const targets = Array.from(root.querySelectorAll<HTMLElement>('[data-reveal]'))
    if (targets.length === 0) return

    const animations: Animation[] = []
    targets.forEach((el, index) => {
      if (typeof el.animate !== 'function') return
      const anim = el.animate(
        [
          { opacity: 0, transform: `translateY(${y}px)` },
          { opacity: 1, transform: 'translateY(0)' },
        ],
        {
          duration,
          delay: Math.min(index, 6) * stagger,
          easing: 'cubic-bezier(0.22, 1, 0.36, 1)',
          fill: 'backwards',
        },
      )
      animations.push(anim)
    })

    return () => {
      for (const anim of animations) {
        try {
          anim.cancel()
        } catch {
          // Ignore environments where Animation.cancel is unavailable.
        }
      }
    }
  }, deps)
}

/**
 * One-shot focus ring pulse when jumping to an evidence card or roadmap task.
 * Interruptible: re-triggering cancels any active pulse immediately.
 */
export function useFocusPulse() {
  const activeRef = useRef<Animation | null>(null)

  useEffect(() => {
    return () => {
      try {
        activeRef.current?.cancel()
      } catch {
        // Ignore cleanup errors.
      }
    }
  }, [])

  return useCallback((el: HTMLElement | null) => {
    if (!el || prefersReducedMotion() || typeof el.animate !== 'function') return
    try {
      activeRef.current?.cancel()
    } catch {
      // Ignore cancel errors.
    }
    activeRef.current = el.animate(
      [
        { boxShadow: '0 0 0 0 var(--mx-ink-soft)' },
        { boxShadow: '0 0 0 4px var(--mx-ink-soft)', offset: 0.32 },
        { boxShadow: '0 0 0 0 transparent' },
      ],
      {
        duration: 540,
        easing: 'cubic-bezier(0.22, 1, 0.36, 1)',
      },
    )
  }, [])
}

let activeBookmarkAnim: Animation | null = null

/**
 * Interruptible single-shot 3px amber bookmark highlight when jumping to an
 * outline heading or evidence paragraph. Cancels cleanly on rapid re-triggers
 * or user scroll.
 */
export function pulseAmberBookmark(el: HTMLElement | null, delayMs = 180): void {
  if (!el || prefersReducedMotion() || typeof el.animate !== 'function') return
  try {
    activeBookmarkAnim?.cancel()
  } catch {
    // Ignore cancel errors.
  }
  activeBookmarkAnim = el.animate(
    [
      { boxShadow: 'inset 3px 0 0 transparent', backgroundColor: 'transparent' },
      { boxShadow: 'inset 3px 0 0 var(--mx-evidence)', backgroundColor: 'var(--mx-evidence-soft)', offset: 0.22 },
      { boxShadow: 'inset 3px 0 0 var(--mx-evidence)', backgroundColor: 'var(--mx-evidence-soft)', offset: 0.54 },
      { boxShadow: 'inset 3px 0 0 transparent', backgroundColor: 'transparent' },
    ],
    {
      delay: delayMs,
      duration: 960,
      easing: 'cubic-bezier(0.22, 1, 0.36, 1)',
    },
  )
}

export function cancelAmberBookmark(): void {
  try {
    activeBookmarkAnim?.cancel()
  } catch {
    // Ignore cancel errors.
  }
  activeBookmarkAnim = null
}

