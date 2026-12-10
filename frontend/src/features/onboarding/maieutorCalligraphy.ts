import { getDesktopBridge } from '../../services/desktopBridge'

export const WEB_INTRO_SEEN_KEY = 'maieutor_intro_seen_v1'
export const DESKTOP_THEME_PREF_KEY = 'maieutor.themeMode'

const SKIP_INTRO_ROUTES = ['/welcome', '/oauth/consent', '/reset-password', '/verify-email', '/privacy']

export interface CalligraphyPoint {
  x: number
  y: number
  ny: number
  s: number
  p: number
  breakBefore: boolean
}

export interface CalligraphyPath {
  pts: CalligraphyPoint[]
  totalLen: number
}

type Point2D = [number, number]
interface CubicSegment {
  points: [Point2D, Point2D, Point2D, Point2D]
  connected: boolean
  weight: number
}

export function clamp(v: number, min = 0, max = 1): number {
  return Math.max(min, Math.min(max, v))
}

export function smoothstep(e0: number, e1: number, x: number): number {
  const t = clamp((x - e0) / (e1 - e0))
  return t * t * (3 - 2 * t)
}

export function easeOutCubic(t: number): number {
  return 1 - Math.pow(1 - clamp(t), 3)
}

export function easeOutExpo(t: number): number {
  return t >= 1 ? 1 : 1 - Math.pow(2, -10 * clamp(t))
}

export function easeInOutSine(t: number): number {
  return -(Math.cos(Math.PI * clamp(t)) - 1) / 2
}

function seg(
  p0: Point2D,
  p1: Point2D,
  p2: Point2D,
  p3: Point2D,
  connected = true,
  weight = 1,
): CubicSegment {
  return { points: [p0, p1, p2, p3], connected, weight }
}

function sampleSegments(segments: CubicSegment[], stepPx = 1.3): CalligraphyPath {
  const pts: CalligraphyPoint[] = []
  let totalLen = 0

  for (const segment of segments) {
    const [p0, p1, p2, p3] = segment.points
    const approx =
      Math.hypot(p1[0] - p0[0], p1[1] - p0[1]) +
      Math.hypot(p2[0] - p1[0], p2[1] - p1[1]) +
      Math.hypot(p3[0] - p2[0], p3[1] - p2[1])
    const steps = Math.max(10, Math.ceil(approx / stepPx))

    for (let i = 0; i <= steps; i++) {
      if (i === 0 && pts.length > 0 && segment.connected) continue
      const u = i / steps
      const mu = 1 - u
      const x = mu * mu * mu * p0[0] + 3 * mu * mu * u * p1[0] + 3 * mu * u * u * p2[0] + u * u * u * p3[0]
      const y = mu * mu * mu * p0[1] + 3 * mu * mu * u * p1[1] + 3 * mu * u * u * p2[1] + u * u * u * p3[1]
      const dx = 3 * mu * mu * (p1[0] - p0[0]) + 6 * mu * u * (p2[0] - p1[0]) + 3 * u * u * (p3[0] - p2[0])
      const dy = 3 * mu * mu * (p1[1] - p0[1]) + 6 * mu * u * (p2[1] - p1[1]) + 3 * u * u * (p3[1] - p2[1])
      const mag = Math.hypot(dx, dy) || 1
      const ny = dy / mag
      const breakBefore = !segment.connected && i === 0

      if (pts.length > 0) {
        const prev = pts[pts.length - 1]
        totalLen += breakBefore ? 0 : Math.hypot(x - prev.x, y - prev.y)
      }

      const pressure = (0.36 + 0.64 * clamp((ny + 0.35) / 1.35, 0, 1)) * segment.weight
      pts.push({ x, y, ny, s: totalLen, p: pressure, breakBefore })
    }
  }

  for (let pass = 0; pass < 3; pass++) {
    const copy = pts.map(pt => pt.p)
    for (let i = 1; i < pts.length - 1; i++) {
      if (pts[i].breakBefore || pts[i + 1].breakBefore) continue
      pts[i].p = (copy[i - 1] + copy[i] * 2 + copy[i + 1]) / 4
    }
  }

  return { pts, totalLen }
}

let cachedPath: CalligraphyPath | null = null

/** Continuous fountain-pen script path for "maieutor" (604x140 optical space). */
export function buildMaieutorCalligraphy(): CalligraphyPath {
  if (cachedPath) return cachedPath
  cachedPath = sampleSegments([
    // m
    seg([24, 88], [35, 68], [48, 65], [50, 74], false),
    seg([50, 74], [48, 90], [43, 106], [40, 118]),
    seg([40, 118], [46, 94], [58, 66], [72, 66]),
    seg([72, 66], [81, 66], [79, 89], [72, 118]),
    seg([72, 118], [78, 94], [91, 66], [105, 66]),
    seg([105, 66], [114, 66], [112, 90], [106, 111]),
    seg([106, 111], [104, 120], [114, 122], [129, 108]),
    // a
    seg([129, 108], [142, 94], [156, 68], [174, 66]),
    seg([174, 66], [156, 67], [142, 86], [143, 105]),
    seg([143, 105], [144, 119], [158, 122], [171, 110]),
    seg([171, 110], [179, 98], [184, 80], [186, 68]),
    seg([186, 68], [183, 86], [179, 104], [178, 113]),
    seg([178, 113], [178, 120], [188, 122], [202, 108]),
    // i
    seg([202, 108], [212, 96], [219, 78], [222, 67]),
    seg([222, 67], [219, 86], [214, 104], [213, 113]),
    seg([213, 113], [213, 120], [223, 122], [239, 107]),
    // e
    seg([239, 107], [259, 96], [276, 84], [276, 71]),
    seg([276, 71], [276, 62], [263, 62], [253, 71]),
    seg([253, 71], [242, 82], [241, 105], [251, 116]),
    seg([251, 116], [261, 122], [279, 118], [293, 105]),
    // u
    seg([293, 105], [303, 92], [309, 76], [312, 67]),
    seg([312, 67], [308, 88], [304, 105], [306, 114]),
    seg([306, 114], [309, 121], [323, 121], [335, 106]),
    seg([335, 106], [343, 92], [348, 76], [350, 67]),
    seg([350, 67], [347, 86], [342, 104], [341, 113]),
    seg([341, 113], [341, 120], [351, 122], [367, 106]),
    // t
    seg([367, 106], [382, 88], [395, 58], [402, 38]),
    seg([402, 38], [397, 66], [390, 96], [388, 112]),
    seg([388, 112], [387, 120], [397, 122], [415, 108]),
    // o
    seg([415, 108], [427, 94], [439, 68], [457, 66]),
    seg([457, 66], [441, 68], [431, 88], [433, 106]),
    seg([433, 106], [435, 119], [450, 122], [464, 114]),
    seg([464, 114], [477, 104], [481, 83], [472, 70]),
    seg([472, 70], [466, 63], [455, 65], [460, 76]),
    seg([460, 76], [467, 85], [485, 84], [501, 74]),
    // r
    seg([501, 74], [511, 66], [518, 63], [522, 68]),
    seg([522, 68], [527, 73], [536, 72], [542, 68]),
    seg([542, 68], [537, 86], [531, 104], [530, 113]),
    seg([530, 113], [530, 120], [541, 122], [559, 111]),
    seg([559, 111], [565, 107], [570, 103], [574, 99]),
    // dot the i & cross the t
    seg([226, 46], [225.5, 47.5], [225, 48.5], [224.5, 50], false, 0.9),
    seg([380, 61], [395, 58], [410, 56], [424, 54], false, 0.72),
  ])
  return cachedPath
}

export function renderMaieutorStroke(
  ctx: CanvasRenderingContext2D,
  path: CalligraphyPath,
  width: number,
  height: number,
  rawProgress: number,
  inkColor: string,
  liveColor: string,
): void {
  const raw = clamp(rawProgress)
  const drawP = raw < 0.5 ? 2 * raw * raw : 1 - Math.pow(-2 * raw + 2, 2.3) / 2
  const drawnLen = drawP * path.totalLen

  ctx.clearRect(0, 0, width, height)
  const scale = Math.min((width * 0.94) / 604, (height * 0.94) / 140)
  const ox = (width - 604 * scale) / 2
  const oy = (height - 140 * scale) / 2 - 12 * scale

  ctx.save()
  ctx.translate(ox, oy)
  ctx.scale(scale, scale)
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'

  const baseNib = 9.8
  for (let i = 1; i < path.pts.length; i++) {
    const prev = path.pts[i - 1]
    const cur = path.pts[i]
    if (cur.s > drawnLen) break
    if (cur.breakBefore) continue
    const tipFade = clamp((drawnLen - cur.s) / 14, 0.2, 1)
    const startTaper = clamp(cur.s / 24, 0.3, 1)
    const endTaper = clamp((path.totalLen - cur.s) / 16, 0.42, 1)
    ctx.beginPath()
    ctx.moveTo(prev.x, prev.y)
    ctx.lineTo(cur.x, cur.y)
    ctx.strokeStyle = inkColor
    ctx.lineWidth = baseNib * cur.p * startTaper * endTaper * (0.45 + 0.55 * tipFade)
    ctx.stroke()
  }

  const sealP = smoothstep(0.92, 1.0, raw)
  if (sealP > 0) {
    const sc = easeOutExpo(sealP)
    ctx.save()
    ctx.translate(585, 111)
    ctx.scale(sc, sc)
    ctx.fillStyle = liveColor
    ctx.beginPath()
    ctx.arc(0, 0, 5.2, 0, Math.PI * 2)
    ctx.fill()
    ctx.restore()
  }
  ctx.restore()
}

function drawCenterBrandMark(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  alpha: number,
  scaleFactor: number,
  isDark: boolean,
): void {
  if (alpha <= 0.01) return
  ctx.save()
  ctx.globalAlpha = alpha
  ctx.translate(w / 2, h / 2)
  ctx.scale(scaleFactor * 2.1, scaleFactor * 2.1)
  ctx.translate(-10, -10)
  ctx.strokeStyle = isDark ? '#F4F1EA' : '#171614'
  ctx.lineWidth = 1.85
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'

  ctx.beginPath()
  ctx.moveTo(3.4, 15.75)
  ctx.lineTo(3.4, 7.9)
  ctx.bezierCurveTo(3.4, 6.65, 4.55, 5.97, 5.65, 6.5)
  ctx.bezierCurveTo(7.15, 7.22, 8.85, 8.2, 10, 9.8)
  ctx.stroke()

  ctx.beginPath()
  ctx.moveTo(16.6, 15.75)
  ctx.lineTo(16.6, 7.9)
  ctx.bezierCurveTo(16.6, 6.65, 15.45, 5.97, 14.35, 6.5)
  ctx.bezierCurveTo(12.85, 7.22, 11.15, 8.2, 10, 9.8)
  ctx.stroke()

  ctx.beginPath()
  ctx.moveTo(10, 9.8)
  ctx.lineTo(10, 16.2)
  ctx.stroke()

  ctx.fillStyle = isDark ? '#E4553A' : '#C8412B'
  ctx.beginPath()
  ctx.arc(10, 4.75, 1.35, 0, Math.PI * 2)
  ctx.fill()
  ctx.restore()
}

export const DAWN_WASH_DURATION_MS = 1850
export const DAWN_WASH_SWAP_MS = 580

/** Draws one frame of the Gemini-inspired warm dawn color bloom and slow reveal. */
export function renderDawnWashFrame(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  originX: number,
  originY: number,
  elapsedMs: number,
  isDark: boolean,
): void {
  const maxR = Math.hypot(Math.max(originX, w - originX), Math.max(originY, h - originY)) * 1.28
  const expandP = easeOutCubic(elapsedMs / 780)
  const fadeOutP = easeInOutSine((elapsedMs - 760) / (DAWN_WASH_DURATION_MS - 760))
  const masterAlpha = 1 - fadeOutP

  ctx.clearRect(0, 0, w, h)
  if (masterAlpha <= 0.004) return

  ctx.save()
  ctx.globalAlpha = masterAlpha

  const r = Math.max(12, expandP * maxR)
  const grad = ctx.createRadialGradient(originX, originY, r * 0.04, originX, originY, r)
  if (!isDark) {
    grad.addColorStop(0, '#F7EFE2')
    grad.addColorStop(0.38, '#F2DFC4')
    grad.addColorStop(0.72, '#EBCAB8')
    grad.addColorStop(0.92, 'rgba(244, 237, 224, 0.92)')
    grad.addColorStop(1, 'rgba(244, 241, 234, 0)')
  } else {
    grad.addColorStop(0, '#362920')
    grad.addColorStop(0.42, '#2A1D19')
    grad.addColorStop(0.76, '#1E1A16')
    grad.addColorStop(1, 'rgba(19, 18, 16, 0)')
  }
  ctx.fillStyle = grad
  ctx.fillRect(0, 0, w, h)

  const blanket = smoothstep(0.45, 0.95, expandP)
  if (blanket > 0) {
    const bg = ctx.createLinearGradient(0, 0, w, h)
    if (!isDark) {
      bg.addColorStop(0, `rgba(248, 240, 225, ${0.93 * blanket})`)
      bg.addColorStop(0.55, `rgba(242, 224, 200, ${0.89 * blanket})`)
      bg.addColorStop(1, `rgba(235, 210, 196, ${0.87 * blanket})`)
    } else {
      bg.addColorStop(0, `rgba(42, 31, 24, ${0.96 * blanket})`)
      bg.addColorStop(0.55, `rgba(30, 23, 20, ${0.95 * blanket})`)
      bg.addColorStop(1, `rgba(21, 19, 17, ${0.95 * blanket})`)
    }
    ctx.fillStyle = bg
    ctx.fillRect(0, 0, w, h)
  }

  const crestIn = smoothstep(420, 760, elapsedMs)
  const crestOut = 1 - smoothstep(920, 1450, elapsedMs)
  drawCenterBrandMark(ctx, w, h, crestIn * crestOut * 0.72, 0.96 + 0.06 * crestIn, isDark)
  ctx.restore()
}

export function shouldShowWebFolioIntro(pathname: string, search = ''): boolean {
  const params = new URLSearchParams(search)
  if (params.get('intro') === '1') return true
  if (params.get('intro') === '0') return false

  // Desktop Electron already plays the native 0ms splash before the app mounts.
  if (getDesktopBridge()) return false

  // Never block the public landing page (now redirects to /today), the coach home,
  // standalone auth/legal flows, or automated headless runs.
  if (pathname === '/' || pathname === '/today' || pathname === '/coach' || SKIP_INTRO_ROUTES.some(prefix => pathname.startsWith(prefix))) return false
  if (typeof navigator !== 'undefined' && navigator.webdriver) return false

  try {
    return localStorage.getItem(WEB_INTRO_SEEN_KEY) !== '1'
  } catch {
    return false
  }
}

export function markWebFolioIntroSeen(): void {
  try {
    localStorage.setItem(WEB_INTRO_SEEN_KEY, '1')
  } catch {
    // ignore restricted storage contexts
  }
}

type ReplayListener = () => void
const replayListeners = new Set<ReplayListener>()

export function subscribeFolioReplay(listener: ReplayListener): () => void {
  replayListeners.add(listener)
  return () => {
    replayListeners.delete(listener)
  }
}

export function requestReplayFolioIntro(): void {
  for (const listener of replayListeners) listener()
}
