import { describe, expect, it } from 'vitest'
import { pinchTransform, zoomAround } from './diagramZoom'

describe('diagramZoom helpers', () => {
  it('zoomAround keeps the focal point anchored while scaling in and out', () => {
    const start = { x: 40, y: 20, scale: 1 }
    const focal = { x: 240, y: 120 }
    const worldX = (focal.x - start.x) / start.scale
    const worldY = (focal.y - start.y) / start.scale

    const zoomedIn = zoomAround(start, 2, focal.x, focal.y)
    expect(zoomedIn.scale).toBe(2)
    expect(zoomedIn.x + worldX * zoomedIn.scale).toBeCloseTo(focal.x, 6)
    expect(zoomedIn.y + worldY * zoomedIn.scale).toBeCloseTo(focal.y, 6)

    const zoomedOut = zoomAround(zoomedIn, 0.5, focal.x, focal.y)
    expect(zoomedOut.scale).toBe(0.5)
    expect(zoomedOut.x + worldX * zoomedOut.scale).toBeCloseTo(focal.x, 6)
    expect(zoomedOut.y + worldY * zoomedOut.scale).toBeCloseTo(focal.y, 6)
  })

  it('pinchTransform scales in and out symmetrically around midpoint', () => {
    const rect = { left: 20, top: 30 }
    const start = { x: 0, y: 0, scale: 1 }

    // Fingers centered at viewport-local (100, 100) => client (120, 130)
    // Spread distance from 100px to 200px => 2x scale
    const inResult = pinchTransform(
      start,
      { x: 70, y: 130 },
      { x: 170, y: 130 },
      { x: 20, y: 130 },
      { x: 220, y: 130 },
      rect,
      0.28,
      2.6,
    )
    expect(inResult.scale).toBeCloseTo(2, 6)
    expect(inResult.x).toBeCloseTo(-100, 6)
    expect(inResult.y).toBeCloseTo(-100, 6)

    // Pinch back from 200px to 100px => 1x scale
    const outResult = pinchTransform(
      inResult,
      { x: 20, y: 130 },
      { x: 220, y: 130 },
      { x: 70, y: 130 },
      { x: 170, y: 130 },
      rect,
      0.28,
      2.6,
    )
    expect(outResult.scale).toBeCloseTo(1, 6)
    expect(outResult.x).toBeCloseTo(0, 6)
    expect(outResult.y).toBeCloseTo(0, 6)
  })

  it('pinchTransform combines pan and zoom while keeping the midpoint world anchor locked', () => {
    const rect = { left: 50, top: 10 }
    const start = { x: 30, y: -15, scale: 1.2 }
    const prevA = { x: 150, y: 110 }
    const prevB = { x: 250, y: 110 }
    const nextA = { x: 140, y: 150 }
    const nextB = { x: 290, y: 150 }

    const prevMidLocalX = (prevA.x + prevB.x) / 2 - rect.left
    const prevMidLocalY = (prevA.y + prevB.y) / 2 - rect.top
    const nextMidLocalX = (nextA.x + nextB.x) / 2 - rect.left
    const nextMidLocalY = (nextA.y + nextB.y) / 2 - rect.top

    const worldX = (prevMidLocalX - start.x) / start.scale
    const worldY = (prevMidLocalY - start.y) / start.scale

    const next = pinchTransform(start, prevA, prevB, nextA, nextB, rect, 0.28, 4)
    expect(next.scale).toBeCloseTo(1.2 * 1.5, 6)
    expect(next.x + worldX * next.scale).toBeCloseTo(nextMidLocalX, 6)
    expect(next.y + worldY * next.scale).toBeCloseTo(nextMidLocalY, 6)
  })

  it('pinchTransform clamps scale to [minScale, maxScale]', () => {
    const rect = { left: 0, top: 0 }
    const start = { x: 0, y: 0, scale: 1 }

    const clampedMax = pinchTransform(
      start,
      { x: 100, y: 100 },
      { x: 110, y: 100 },
      { x: 0, y: 100 },
      { x: 500, y: 100 },
      rect,
      0.28,
      2.6,
    )
    expect(clampedMax.scale).toBe(2.6)

    const clampedMin = pinchTransform(
      start,
      { x: 0, y: 100 },
      { x: 400, y: 100 },
      { x: 199, y: 100 },
      { x: 201, y: 100 },
      rect,
      0.28,
      2.6,
    )
    expect(clampedMin.scale).toBe(0.28)
  })

  it('pinchTransform guards against zero or tiny initial finger distance (< 4px)', () => {
    const rect = { left: 10, top: 20 }
    const start = { x: 12, y: 34, scale: 1.25 }

    const samePoint = pinchTransform(
      start,
      { x: 100, y: 100 },
      { x: 100, y: 100 },
      { x: 120, y: 110 },
      { x: 220, y: 110 },
      rect,
      0.28,
      2.6,
    )
    expect(samePoint.scale).toBe(1.25)
    expect(Number.isFinite(samePoint.x)).toBe(true)
    expect(Number.isFinite(samePoint.y)).toBe(true)
    // Midpoint moved by (+70, +10), so translation pans cleanly without blowing up scale
    expect(samePoint.x).toBeCloseTo(12 + 70, 6)
    expect(samePoint.y).toBeCloseTo(34 + 10, 6)

    const tinyGap = pinchTransform(
      start,
      { x: 100, y: 100 },
      { x: 102, y: 101 },
      { x: 100, y: 100 },
      { x: 102, y: 101 },
      rect,
      0.28,
      2.6,
    )
    expect(tinyGap).toEqual(start)
  })
})
