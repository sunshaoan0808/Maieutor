import { describe, expect, it } from 'vitest'
import { SPRINGS, getSpringTokens, sampleSpring } from './springs'

describe('physics spring generator', () => {
  it('samples endpoints cleanly at 0 and 1', () => {
    for (const curve of Object.values(SPRINGS)) {
      expect(curve.ease(0)).toBe(0)
      expect(curve.ease(1)).toBe(1)
      expect(curve.css.startsWith('linear(0, ')).toBe(true)
      expect(curve.css.endsWith(', 1)')).toBe(true)
      expect(curve.css.split(',').length).toBe(45)
    }
  })

  it('produces gentle overshoot for underdamped presets (std/pop)', () => {
    const peak = (ease: (u: number) => number) => {
      let max = 0
      for (let i = 0; i <= 100; i++) max = Math.max(max, ease(i / 100))
      return max
    }
    expect(peak(SPRINGS.std.ease)).toBeGreaterThan(1.02)
    expect(peak(SPRINGS.pop.ease)).toBeGreaterThan(1.07)
    expect(peak(SPRINGS.soft.ease)).toBeLessThan(1.01)
  })

  it('handles critically damped zeta >= 1 without NaN', () => {
    const critical = sampleSpring(1, 0.35)
    expect(critical.ms).toBe(350)
    expect(Number.isFinite(critical.ease(0.5))).toBe(true)
  })

  it('emits all four timing functions and durations', () => {
    const tokens = getSpringTokens()
    expect(Object.keys(tokens)).toEqual([
      '--mx-spring',
      '--mx-spring-soft',
      '--mx-spring-pop',
      '--mx-spring-snap',
      '--mx-t-spring',
      '--mx-t-spring-soft',
      '--mx-t-spring-pop',
      '--mx-t-spring-snap',
    ])
  })
})
