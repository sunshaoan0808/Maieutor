/*
 * Physics-based CSS linear() spring generator.
 * Samples the analytical underdamped / critically damped harmonic oscillator
 * into 44 control points and injects --mx-spring* tokens onto :root, with
 * automatic cubic-bezier fallback for older engines.
 */

export interface SpringCurve {
  readonly ms: number
  readonly css: string
  readonly ease: (u: number) => number
}

function dampedSpring(zeta: number, omega: number, t: number): number {
  if (zeta < 1) {
    const wd = omega * Math.sqrt(1 - zeta * zeta)
    return 1 - Math.exp(-zeta * omega * t) * (Math.cos(wd * t) + ((zeta * omega) / wd) * Math.sin(wd * t))
  }
  return 1 - Math.exp(-omega * t) * (1 + omega * t)
}

export function sampleSpring(zeta: number, durationSec: number, steps = 44): SpringCurve {
  const omega = 4 / (zeta * durationSec)
  const ease = (u: number) => {
    if (u <= 0) return 0
    if (u >= 1) return 1
    return dampedSpring(zeta, omega, u * durationSec)
  }
  const pts: string[] = []
  for (let i = 0; i <= steps; i++) {
    const val = i === steps ? 1 : ease(i / steps)
    pts.push(String(Math.round(val * 10000) / 10000))
  }
  return {
    ms: Math.round(durationSec * 1000),
    css: `linear(${pts.join(', ')})`,
    ease,
  }
}

export const SPRINGS = {
  soft: sampleSpring(0.9, 0.42),
  std: sampleSpring(0.72, 0.5),
  pop: sampleSpring(0.6, 0.56),
  snap: sampleSpring(0.9, 0.26),
} as const

const FALLBACKS = {
  soft: 'cubic-bezier(0.2, 0.9, 0.25, 1)',
  std: 'cubic-bezier(0.3, 1.25, 0.4, 1)',
  pop: 'cubic-bezier(0.34, 1.5, 0.5, 1)',
  snap: 'cubic-bezier(0.2, 0.9, 0.25, 1)',
} as const

let linearSupport: boolean | null = null

export function supportsCssLinearEasing(): boolean {
  if (linearSupport !== null) return linearSupport
  try {
    linearSupport =
      typeof CSS !== 'undefined' && typeof CSS.supports === 'function' && CSS.supports('transition-timing-function', 'linear(0, 1)')
  } catch {
    linearSupport = false
  }
  return linearSupport
}

export function getSpringTokens(): Record<string, string> {
  const ok = supportsCssLinearEasing()
  return {
    '--mx-spring': ok ? SPRINGS.std.css : FALLBACKS.std,
    '--mx-spring-soft': ok ? SPRINGS.soft.css : FALLBACKS.soft,
    '--mx-spring-pop': ok ? SPRINGS.pop.css : FALLBACKS.pop,
    '--mx-spring-snap': ok ? SPRINGS.snap.css : FALLBACKS.snap,
    '--mx-t-spring': `${SPRINGS.std.ms}ms`,
    '--mx-t-spring-soft': `${SPRINGS.soft.ms}ms`,
    '--mx-t-spring-pop': `${SPRINGS.pop.ms}ms`,
    '--mx-t-spring-snap': `${SPRINGS.snap.ms}ms`,
  }
}

let installed = false

/** Inject spring timing-function tokens onto documentElement once before first paint. */
export function installSpringTokens(): void {
  if (installed || typeof document === 'undefined') return
  installed = true
  const root = document.documentElement.style
  for (const [key, value] of Object.entries(getSpringTokens())) {
    root.setProperty(key, value)
  }
}
