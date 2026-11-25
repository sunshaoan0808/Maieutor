import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { Button, IconButton, toast } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import { useShell } from '../../app/shell/shellStore'
import { routeWithCoachAttempt, safeInternalRoute } from '../../app/coachRoutes'
import { shouldInterrupt } from '../../app/shell/globalBehaviours'
import { markCoachNudgeShown, recordCoachNudgeFeedback, startCoachNudgeAction } from '../../services/coachApi'
import { getNotificationUnreadCount, listNotifications, markNotificationRead } from '../../services/notificationApi'
import { captureApiSession } from '../../services/sessionScope'
import { refreshNotifications } from '../notifications/NotificationBell'
import { syncCompanionAcrossTabs, useCompanion, type OrbPosition, type Utterance } from './companionStore'
import { QuickChat } from './QuickChat'
import s from './companion.module.css'

const BUBBLE_MS = 15_000
const DRAG_THRESHOLD = 5

function useViewport() {
  const read = () => ({ w: window.innerWidth, h: window.innerHeight })
  const [vp, setVp] = useState(read)
  useEffect(() => {
    const onResize = () => setVp(read())
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  return vp
}

function geometry(vp: { w: number; h: number }) {
  const narrow = vp.w <= 640
  const size = narrow ? 48 : 56
  const margin = narrow ? 16 : 20
  return { narrow, size, margin, maxTop: Math.max(margin, vp.h - size - margin) }
}

/** Where the orb sits for a stored position. */
export function orbBox(position: OrbPosition, vp: { w: number; h: number }) {
  const g = geometry(vp)
  const top = g.margin + position.y * (g.maxTop - g.margin)
  const left = position.side === 'left' ? g.margin : vp.w - g.size - g.margin
  return { ...g, top, left }
}

/** Snap a dropped orb to the nearer side, keeping its height. */
export function snapPosition(left: number, top: number, vp: { w: number; h: number }): OrbPosition {
  const g = geometry(vp)
  const side = left + g.size / 2 < vp.w / 2 ? 'left' : 'right'
  const span = g.maxTop - g.margin
  const y = span > 0 ? Math.min(1, Math.max(0, (top - g.margin) / span)) : 1
  return { side, y }
}

const onCoachPage = (pathname: string) => pathname === '/' || pathname.startsWith('/conversations')

export function CoachOrb({ ready }: { ready: boolean }) {
  const userId = useAuthStore(st => st.user?.id)
  // A new instance per account: its chat, speech and requests never cross accounts.
  return userId ? <AccountOrb key={userId} userId={userId} ready={ready} /> : null
}

function AccountOrb({ userId, ready }: { userId: number; ready: boolean }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { pathname } = useLocation()
  const immersive = useShell(st => st.immersive)
  const covered = useShell(st => st.settingsOpen || st.onboardingOpen || st.conflictsOpen || st.commandOpen || st.mobileNavOpen)
  const createdAt = useAuthStore(st => st.user?.created_at)
  const { enabled, open, speech, position, setUser, setOpen, hush, setPosition, askAbout } = useCompanion()
  const vp = useViewport()
  const box = orbBox(position, vp)
  const [busy, setBusy] = useState(false)
  const [live, setLive] = useState<{ left: number; top: number } | null>(null)
  const drag = useRef<{ x: number; y: number; left: number; top: number; moved: boolean } | null>(null)
  const suppressClick = useRef(false)
  const hidden = !ready || !enabled || immersive || onCoachPage(pathname)
  const [visible, setVisible] = useState(() => document.visibilityState !== 'hidden')
  const canSpeak = visible && !hidden && !open && !covered
  const expired = speech !== null && 'expiresAt' in speech && speech.expiresAt <= Date.now()
  const prompt = canSpeak && !expired ? speech : null
  const shown = useRef(new Set<string>())

  useEffect(() => {
    setUser(userId)
    return () => setUser(null)
  }, [setUser, userId])
  useEffect(() => syncCompanionAcrossTabs(), [])
  useEffect(() => {
    const update = () => setVisible(document.visibilityState !== 'hidden')
    document.addEventListener('visibilitychange', update)
    return () => document.removeEventListener('visibilitychange', update)
  }, [])
  useEffect(() => { if (hidden && open) setOpen(false) }, [hidden, open, setOpen])

  // The same unread count the bell shows; the orb wears it as a dot.
  const scope = useMemo(() => captureApiSession(), [userId])
  const unread = useQuery({
    queryKey: ['notifications', userId, 'count'],
    queryFn: ({ signal }) => getNotificationUnreadCount(signal, scope),
    enabled: ready && enabled,
    staleTime: 10_000, refetchInterval: 60_000, refetchIntervalInBackground: false, retry: false,
  })
  const count = unread.data ?? 0

  // Important coach nudges created on the server (e.g. the proactive coach) arrive through the bell feed.
  const speakable = useQuery({
    queryKey: ['notifications', userId, 'speakable', count],
    queryFn: ({ signal }) => listNotifications({ limit: 10, unreadOnly: true }, signal, scope),
    enabled: ready && enabled && count > 0,
    staleTime: 30_000, retry: false,
  })
  useEffect(() => {
    if (!shouldInterrupt('high', createdAt)) return
    const item = (speakable.data?.items ?? []).find(n =>
      n.kind === 'coach' && n.priority === 'high' && n.source_type === 'coach_nudge' && n.source_id
      && !useCompanion.getState().said.includes(n.source_id))
    if (!item?.source_id) return
    useCompanion.getState().say({
      kind: 'coach', nudgeId: item.source_id, title: item.title, body: item.body,
      route: item.route, actionLabel: item.action_label,
    }, userId)
  }, [createdAt, speakable.data, userId])

  // Count a suggestion as shown only after the bubble can actually appear.
  useEffect(() => {
    if (prompt?.kind !== 'coach' || shown.current.has(prompt.nudgeId)) return
    shown.current.add(prompt.nudgeId)
    void markCoachNudgeShown(prompt.nudgeId)
  }, [prompt])

  // Hidden tabs, overlays and full-screen learning don't consume the reading time.
  const [holding, setHolding] = useState(false)
  useEffect(() => {
    if (canSpeak && expired) { hush(); return }
    if (!prompt || holding) return
    const delay = 'expiresAt' in prompt
      ? Math.max(0, Math.min(BUBBLE_MS, prompt.expiresAt - Date.now()))
      : BUBBLE_MS
    const timer = window.setTimeout(hush, delay)
    return () => window.clearTimeout(timer)
  }, [canSpeak, expired, holding, hush, prompt])

  const start = async (u: Utterance) => {
    hush()
    if (u.kind === 'day_completion') {
      u.openSummary()
      return
    }
    if (u.kind === 'review') {
      navigate('/review')
      void markNotificationRead(u.notificationId, scope)
        .then(() => refreshNotifications(qc))
        .catch(() => undefined)
      return
    }
    const started = await startCoachNudgeAction(u.nudgeId)
    if (scope.signal.aborted) return
    refreshNotifications(qc)
    const target = safeInternalRoute(started?.nudge.route) ?? safeInternalRoute(u.route)
    if (started && target) navigate(routeWithCoachAttempt(target, started.attempt, u.nudgeId))
    else if (target) navigate(target)
    else if (!started) toast.error('暂时无法开始这条建议，请稍后再试')
  }
  const feedback = async (u: Extract<Utterance, { kind: 'coach' }>, outcome: 'later' | 'too_disruptive') => {
    hush()
    await recordCoachNudgeFeedback(u.nudgeId, { outcome })
    refreshNotifications(qc)
  }

  const onBusy = useCallback((v: boolean) => setBusy(v), [])
  if (hidden) return null

  const left = live?.left ?? box.left
  const top = live?.top ?? box.top
  const lower = top + box.size / 2 > vp.h / 2
  const beside: CSSProperties = position.side === 'right'
    ? { right: vp.w - left + 12 }
    : { left: left + box.size + 12 }
  // On phones a side-by-side bubble can run beyond the viewport. Center it and place it above/below the orb instead.
  const bubbleStyle: CSSProperties = box.narrow
    ? { left: box.margin, right: box.margin, width: 'auto', ...(lower ? { bottom: vp.h - top + 8 } : { top: top + box.size + 8 }) }
    : { ...beside, ...(lower ? { bottom: vp.h - top - box.size } : { top }) }
  const panelHeight = Math.min(544, vp.h - 32)
  const panelStyle: CSSProperties = {
    ...beside,
    top: Math.min(Math.max(16, lower ? top + box.size - panelHeight : top), Math.max(16, vp.h - panelHeight - 16)),
  }
  const state = busy ? 'thinking' : prompt ? 'speaking' : 'idle'
  const label = prompt ? '教练有话对你说' : open ? '收起和教练的聊天' : '和教练聊天'

  return (
    <>
      {!(open && box.narrow) && (
        <button
          type="button"
          className={s.orb}
          style={{ left, top }}
          data-state={state}
          data-dragging={drag.current?.moved || undefined}
          aria-label={count ? `${label}（${count} 条未读通知）` : label}
          aria-expanded={open}
          onPointerDown={e => {
            if (e.button !== 0) return
            e.currentTarget.setPointerCapture(e.pointerId)
            drag.current = { x: e.clientX, y: e.clientY, left, top, moved: false }
          }}
          onPointerMove={e => {
            const d = drag.current
            if (!d) return
            const dx = e.clientX - d.x
            const dy = e.clientY - d.y
            if (!d.moved && Math.hypot(dx, dy) < DRAG_THRESHOLD) return
            d.moved = true
            setLive({
              left: Math.min(Math.max(0, d.left + dx), vp.w - box.size),
              top: Math.min(Math.max(box.margin, d.top + dy), box.maxTop),
            })
          }}
          onPointerUp={() => {
            const d = drag.current
            drag.current = null
            if (!d?.moved || !live) return
            suppressClick.current = true
            setPosition(snapPosition(live.left, live.top, vp))
            setLive(null)
          }}
          onPointerCancel={() => { drag.current = null; setLive(null) }}
          onClick={() => {
            if (suppressClick.current) { suppressClick.current = false; return }
            setOpen(!open)
          }}
        >
          <span className={s.face} aria-hidden>
            <i className={s.cheek} />
            <i className={s.eye} />
            <i className={s.eye} />
            <i className={s.cheek} />
          </span>
          {count > 0 && <span className={s.dot} aria-hidden />}
        </button>
      )}

      {prompt && (
        <aside
          className={s.bubble}
          style={bubbleStyle}
          role="status"
          aria-live="polite"
          onPointerEnter={() => setHolding(true)}
          onPointerLeave={() => setHolding(false)}
          onFocus={() => setHolding(true)}
          onBlur={() => setHolding(false)}
        >
          <span className={s.bubbleFrom}>教练</span>
          <h3>{prompt.title}</h3>
          {prompt.body && <p>{prompt.body}</p>}
          <span className={s.bubbleClose}>
            <IconButton label="收起" size="sm" onClick={hush}>
              <X />
            </IconButton>
          </span>
          <div className={s.bubbleActions}>
            <Button size="sm" variant="primary" onClick={() => void start(prompt)}>
              {prompt.actionLabel || (prompt.kind === 'review' ? '去复习' : '开始')}
            </Button>
            {prompt.kind === 'coach' && <>
              <Button size="sm" variant="ghost" onClick={() => void feedback(prompt, 'later')}>稍后</Button>
              <Button size="sm" variant="ghost" onClick={() => void feedback(prompt, 'too_disruptive')}>太打扰</Button>
              <span className={s.spacer} />
              <Button size="sm" variant="soft" onClick={() => askAbout(prompt.title)}>问问教练</Button>
            </>}
          </div>
        </aside>
      )}

      {open && <QuickChat userId={userId} style={panelStyle} onBusy={onBusy} onClose={() => setOpen(false)} />}
    </>
  )
}
