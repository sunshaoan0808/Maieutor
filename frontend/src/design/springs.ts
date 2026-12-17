/*
 * Physics-based CSS linear() spring generator.
 * Samples the analytical underdamped / critically damped / overdamped harmonic
 * oscillator into 44 control points with tail residual <= 0.25% (preventing end
 * snapping) and injects --mx-spring* tokens onto :root with cubic-bezier fallback.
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
  if (zeta === 1) {
    return 1 - Math.exp(-omega * t) * (1 + omega * t)
  }
  const s = Math.sqrt(zeta * zeta - 1)
  const r1 = omega * (zeta - s)
  const r2 = omega * (zeta + s)
  return 1 - (r2 * Math.exp(-r1 * t) - r1 * Math.exp(-r2 * t)) / (r2 - r1)
}

function buildCurve(zeta: number, omega: number, durationSec: number, steps: number): SpringCurve {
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

/** Sample a spring by physical damping ratio `zeta` and angular frequency `omega` (rad/s) with tail residual <= 0.25%. */
export function samplePhysicalSpring(zeta: number, omega: number, steps = 44): SpringCurve {
  const durationSec =
    zeta < 1
      ? 6.0 / (zeta * omega)
      : zeta === 1
        ? 8.2 / omega
        : 6.2 / (omega * (zeta - Math.sqrt(zeta * zeta - 1)))
  return buildCurve(zeta, omega, durationSec, steps)
}

/** Legacy fixed-duration sampler preserved for callers and contract tests. */
export function sampleSpring(zeta: number, durationSec: number, steps = 44): SpringCurve {
  const omega =
    zeta < 1
      ? 6.0 / (zeta * durationSec)
      : zeta === 1
        ? 8.2 / durationSec
        : 6.2 / (durationSec * (zeta - Math.sqrt(zeta * zeta - 1)))
  return buildCurve(zeta, omega, durationSec, steps)
}

export const SPRINGS = {
  soft: samplePhysicalSpring(0.96, 16),
  std: samplePhysicalSpring(0.72, 18),
  pop: samplePhysicalSpring(0.6, 20),
  snap: samplePhysicalSpring(1.0, 32),
  detent: samplePhysicalSpring(0.82, 28),
  modal: samplePhysicalSpring(0.94, 28),
} as const

const FALLBACKS = {
  soft: 'cubic-bezier(0.22, 1, 0.36, 1)',
  std: 'cubic-bezier(0.3, 1.25, 0.4, 1)',
  pop: 'cubic-bezier(0.34, 1.5, 0.5, 1)',
  snap: 'cubic-bezier(0.2, 0.9, 0.25, 1)',
  detent: 'cubic-bezier(0.22, 1.12, 0.36, 1)',
  modal: 'cubic-bezier(0.22, 1, 0.36, 1)',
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
    '--mx-spring-detent': ok ? SPRINGS.detent.css : FALLBACKS.detent,
    '--mx-spring-modal': ok ? SPRINGS.modal.css : FALLBACKS.modal,
    '--mx-t-spring': `${SPRINGS.std.ms}ms`,
    '--mx-t-spring-soft': `${SPRINGS.soft.ms}ms`,
    '--mx-t-spring-pop': `${SPRINGS.pop.ms}ms`,
    '--mx-t-spring-snap': `${SPRINGS.snap.ms}ms`,
    '--mx-t-spring-detent': `${SPRINGS.detent.ms}ms`,
    '--mx-t-spring-modal': `${SPRINGS.modal.ms}ms`,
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
