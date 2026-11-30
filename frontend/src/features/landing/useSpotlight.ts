import type { PointerEvent } from 'react'

/** Updates local spotlight coordinates on a card for mouse-tracking glow effects. */
export function handleSpotlightMove(event: PointerEvent<HTMLElement>) {
  const el = event.currentTarget
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return
  const x = ((event.clientX - rect.left) / rect.width) * 100
  const y = ((event.clientY - rect.top) / rect.height) * 100
  el.style.setProperty('--mx-spot-x', `${x.toFixed(1)}%`)
  el.style.setProperty('--mx-spot-y', `${y.toFixed(1)}%`)
}

/** Combines radial spotlight tracking with subtle 3D perspective tilt. */
export function handleTiltMove(event: PointerEvent<HTMLElement>, maxDeg = 5.5) {
  const el = event.currentTarget
  const rect = el.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return
  const px = (event.clientX - rect.left) / rect.width
  const py = (event.clientY - rect.top) / rect.height
  el.style.setProperty('--mx-spot-x', `${(px * 100).toFixed(1)}%`)
  el.style.setProperty('--mx-spot-y', `${(py * 100).toFixed(1)}%`)
  const rx = (0.5 - py) * maxDeg * 2
  const ry = (px - 0.5) * maxDeg * 2
  el.style.setProperty('--mx-tilt-x', `${rx.toFixed(2)}deg`)
  el.style.setProperty('--mx-tilt-y', `${ry.toFixed(2)}deg`)
}

export function handleTiltLeave(event: PointerEvent<HTMLElement>) {
  const el = event.currentTarget
  el.style.setProperty('--mx-tilt-x', '0deg')
  el.style.setProperty('--mx-tilt-y', '0deg')
}
