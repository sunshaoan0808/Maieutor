import { describe, expect, it } from 'vitest'
import { SPRINGS, getSpringTokens, samplePhysicalSpring, sampleSpring } from './springs'

describe('physics spring generator', () => {
  it('samples endpoints cleanly at 0 and 1 with smooth tail convergence', () => {
    for (const curve of Object.values(SPRINGS)) {
      expect(curve.ease(0)).toBe(0)
      expect(curve.ease(1)).toBe(1)
      expect(curve.css.startsWith('linear(0, ')).toBe(true)
      expect(curve.css.endsWith(', 1)')).toBe(true)
      const pts = curve.css
        .slice('linear('.length, -1)
        .split(',')
        .map(s => Number(s.trim()))
      expect(pts.length).toBe(45)
      // Tail residual must not jump abruptly to 1 on the final step
      expect(Math.abs(1 - pts[pts.length - 2])).toBeLessThan(0.015)
    }
  })

  it('produces genuinely distinct snap vs soft curves and calibrated overshoot', () => {
    const peak = (ease: (u: number) => number) => {
      let max = 0
      for (let i = 0; i <= 100; i++) max = Math.max(max, ease(i / 100))
      return max
    }
    expect(SPRINGS.snap.css).not.toBe(SPRINGS.soft.css)
    expect(peak(SPRINGS.std.ease)).toBeGreaterThan(1.02)
    expect(peak(SPRINGS.pop.ease)).toBeGreaterThan(1.07)
    expect(peak(SPRINGS.detent.ease)).toBeGreaterThan(1.005)
    expect(peak(SPRINGS.detent.ease)).toBeLessThan(1.025)
    expect(peak(SPRINGS.soft.ease)).toBeLessThan(1.01)
    expect(peak(SPRINGS.snap.ease)).toBeLessThanOrEqual(1.0001)
  })

  it('handles critically damped zeta = 1 and overdamped zeta > 1 without NaN', () => {
    const critical = sampleSpring(1, 0.35)
    expect(critical.ms).toBe(350)
    expect(Number.isFinite(critical.ease(0.5))).toBe(true)

    const overdamped = samplePhysicalSpring(1.3, 24)
    expect(overdamped.ms).toBeGreaterThan(0)
    expect(Number.isFinite(overdamped.ease(0.5))).toBe(true)
    expect(overdamped.ease(0.5)).toBeGreaterThan(0.5)
    expect(overdamped.ease(0.5)).toBeLessThan(1)
  })

  it('emits all six timing functions and durations', () => {
    const tokens = getSpringTokens()
    expect(Object.keys(tokens)).toEqual([
      '--mx-spring',
      '--mx-spring-soft',
      '--mx-spring-pop',
      '--mx-spring-snap',
      '--mx-spring-detent',
      '--mx-spring-modal',
      '--mx-t-spring',
      '--mx-t-spring-soft',
      '--mx-t-spring-pop',
      '--mx-t-spring-snap',
      '--mx-t-spring-detent',
      '--mx-t-spring-modal',
    ])
  })
})
