import { useEffect, type RefObject } from 'react'

export type DiagramTransform = { x: number; y: number; scale: number }

export function zoomAround(current: DiagramTransform, scale: number, x: number, y: number): DiagramTransform {
  const ratio = scale / current.scale
  return { x: x - (x - current.x) * ratio, y: y - (y - current.y) * ratio, scale }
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
