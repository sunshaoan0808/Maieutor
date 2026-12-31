import { useEffect, type RefObject } from 'react'

export type DiagramTransform = { x: number; y: number; scale: number }
export type DiagramPoint = { x: number; y: number }

export function zoomAround(current: DiagramTransform, scale: number, x: number, y: number): DiagramTransform {
  const ratio = scale / current.scale
  return { x: x - (x - current.x) * ratio, y: y - (y - current.y) * ratio, scale }
}

export function pinchTransform(
  current: DiagramTransform,
  prevA: DiagramPoint,
  prevB: DiagramPoint,
  nextA: DiagramPoint,
  nextB: DiagramPoint,
  rect: Pick<DOMRectReadOnly, 'left' | 'top'>,
  minScale: number,
  maxScale: number,
): DiagramTransform {
  const prevMidX = (prevA.x + prevB.x) / 2 - rect.left
  const prevMidY = (prevA.y + prevB.y) / 2 - rect.top
  const nextMidX = (nextA.x + nextB.x) / 2 - rect.left
  const nextMidY = (nextA.y + nextB.y) / 2 - rect.top

  const panned: DiagramTransform = {
    x: current.x + (nextMidX - prevMidX),
    y: current.y + (nextMidY - prevMidY),
    scale: current.scale,
  }

  const prevDist = Math.hypot(prevB.x - prevA.x, prevB.y - prevA.y)
  const nextDist = Math.hypot(nextB.x - nextA.x, nextB.y - nextA.y)
  if (prevDist < 4 || !Number.isFinite(nextDist) || nextDist <= 0) {
    return panned
  }

  const clampedScale = Math.min(maxScale, Math.max(minScale, current.scale * (nextDist / prevDist)))
  return zoomAround(panned, clampedScale, nextMidX, nextMidY)
}

export function useDiagramWheel(
  ref: RefObject<HTMLElement>,
  zoom: (factor: number, x: number, y: number) => void,
) {
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const onWheel = (event: WheelEvent) => {
      if (!event.deltaY) return
      event.preventDefault()
      const rect = el.getBoundingClientRect()
      zoom(event.deltaY < 0 ? 1.12 : 1 / 1.12, event.clientX - rect.left, event.clientY - rect.top)
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [ref, zoom])
}
