import { useSyncExternalStore, type CSSProperties, type ReactNode } from 'react'
import * as RToast from '@radix-ui/react-toast'
import { Check, CircleAlert, Info, Quote, TriangleAlert, X } from 'lucide-react'
import { Button, IconButton } from './controls'
import s from './overlays.module.css'

/*
 * App-wide notifications. `toast.*` is callable from anywhere (services,
 * stores, event handlers); <Toaster/> renders the queue.
 * Single clock ownership: Radix Toast owns auto-dismiss so hover/focus/window-blur
 * pause automatically; this module only owns post-exit DOM removal cleanup.
 */

export type ToastTone = 'info' | 'success' | 'warning' | 'danger' | 'evidence'

export interface ToastAction {
  label: string
  onClick: () => void
  variant?: 'primary' | 'secondary' | 'ghost'
}

export interface ToastItem {
  id: string
  revision: number
  tone: ToastTone
  title: ReactNode
  description?: ReactNode
  actions?: ToastAction[]
  /** ms; 0 keeps it until dismissed */
  duration: number
  open: boolean
  dedupeKey?: string
  updatedAt: number
}

type Listener = () => void

let items: ToastItem[] = []
const listeners = new Set<Listener>()
const removeTimers = new Map<string, number>()
let seq = 0

export const TOAST_EXIT_REMOVE_MS = 160

function clearRemoveTimer(id: string) {
  const timer = removeTimers.get(id)
  if (timer !== undefined) {
    window.clearTimeout(timer)
    removeTimers.delete(id)
  }
}

function pruneOrphanTimers() {
  const alive = new Set(items.map(t => t.id))
  for (const id of removeTimers.keys()) {
    if (!alive.has(id)) clearRemoveTimer(id)
  }
}

function emit() {
  for (const l of listeners) l()
}

function subscribe(l: Listener) {
  listeners.add(l)
  return () => listeners.delete(l)
}

function snapshot() {
  return items
}

const MAX_VISIBLE = 4
const BURST_WINDOW_MS = 500

function textFingerprint(node: ReactNode): string | null {
  if (node == null || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') {
    return String(node).trim().replace(/\s+/g, ' ')
  }
  return null
}

function dedupeKeyFor(
  tone: ToastTone,
  title: ReactNode,
  description: ReactNode,
  actions?: ToastAction[],
): string | undefined {
  // Actionable undo toasts should never silently collapse distinct targets unless given an explicit id/dedupeKey.
  if (actions && actions.length > 0) return undefined
  const titleText = textFingerprint(title)
  const descText = textFingerprint(description)
  if (titleText === null || descText === null) return undefined
  return `${tone}\u0000${titleText}\u0000${descText}`
}

function trimQueue(list: ToastItem[]): ToastItem[] {
  const persistent = list.filter(t => t.duration === 0)
  const transient = list.filter(t => t.duration !== 0).slice(-(MAX_VISIBLE + 2))
  return [...persistent, ...transient]
}

function push(
  tone: ToastTone,
  title: ReactNode,
  opts: { description?: ReactNode; actions?: ToastAction[]; duration?: number; id?: string; dedupeKey?: string } = {},
): string {
  const now = Date.now()
  const duration = opts.duration ?? (opts.actions?.length ? 6000 : tone === 'danger' ? 4500 : 2500)
  const dedupeKey = opts.id ? undefined : (opts.dedupeKey ?? dedupeKeyFor(tone, title, opts.description, opts.actions))
  const existingById = opts.id ? items.find(t => t.id === opts.id) : undefined
  const existingDup =
    !existingById && dedupeKey ? [...items].reverse().find(t => t.open && t.dedupeKey === dedupeKey) : undefined

  const id =
    opts.id ?? (existingDup && now - existingDup.updatedAt < BURST_WINDOW_MS ? existingDup.id : `t${++seq}`)
  const prev = existingById ?? existingDup
  const next: ToastItem = {
    id,
    revision: (prev?.revision ?? 0) + 1,
    tone,
    title,
    description: opts.description,
    actions: opts.actions,
    duration,
    open: true,
    dedupeKey,
    updatedAt: now,
  }

  clearRemoveTimer(id)
  if (existingById) {
    items = items.map(t => (t.id === id ? next : t))
  } else if (existingDup) {
    items = trimQueue([...items.filter(t => t.dedupeKey !== dedupeKey), next])
  } else {
    items = trimQueue([...items, next])
  }
  pruneOrphanTimers()
  emit()
  return id
}

function dismiss(id?: string) {
  const targets: string[] = []
  items = items.map(t => {
    if (id === undefined || t.id === id) {
      targets.push(t.id)
      return t.open ? { ...t, open: false } : t
    }
    return t
  })
  emit()
  for (const targetId of targets) {
    clearRemoveTimer(targetId)
    const timer = window.setTimeout(() => {
      removeTimers.delete(targetId)
      const prevLen = items.length
      items = items.filter(t => !(t.id === targetId && !t.open))
      if (items.length !== prevLen) emit()
    }, TOAST_EXIT_REMOVE_MS)
    removeTimers.set(targetId, timer)
  }
}

type ToastOpts = { description?: ReactNode; actions?: ToastAction[]; duration?: number; id?: string; dedupeKey?: string }

export const toast = {
  info: (title: ReactNode, opts?: ToastOpts) => push('info', title, opts),
  success: (title: ReactNode, opts?: ToastOpts) => push('success', title, opts),
  warning: (title: ReactNode, opts?: ToastOpts) => push('warning', title, opts),
  error: (title: ReactNode, opts?: ToastOpts) => push('danger', title, opts),
  evidence: (title: ReactNode, opts?: ToastOpts) => push('evidence', title, opts),
  dismiss,
}

const ICONS: Record<ToastTone, ReactNode> = {
  info: <Info />,
  success: <Check />,
  warning: <TriangleAlert />,
  danger: <CircleAlert />,
  evidence: <Quote />,
}

export function Toaster() {
  const list = useSyncExternalStore(subscribe, snapshot, snapshot)
  const persistent = list.filter(t => t.duration === 0)
  const transient = list.filter(t => t.duration !== 0).slice(-MAX_VISIBLE)
  const visible = [...persistent, ...transient]
  return (
    <RToast.Provider swipeDirection="left" label="通知">
      {visible.map(t => {
        const hasActionTimer = Boolean(t.actions && t.actions.length > 0 && t.duration > 0)
        return (
          <RToast.Root
            key={`${t.id}:${t.revision}`}
            className={s.toast}
            data-tone={t.tone}
            data-has-timer={hasActionTimer || undefined}
            style={hasActionTimer ? ({ '--toast-duration': `${t.duration}ms` } as CSSProperties) : undefined}
            open={t.open}
            duration={t.duration === 0 ? Infinity : t.duration}
            type={t.tone === 'danger' ? 'foreground' : 'background'}
            onOpenChange={o => {
              if (!o) dismiss(t.id)
            }}
          >
            <span className={s.toastIcon} aria-hidden>
              {ICONS[t.tone]}
            </span>
            <div className={s.toastBody}>
              <RToast.Title className={s.toastTitle}>{t.title}</RToast.Title>
              {t.description && <RToast.Description className={s.toastDesc}>{t.description}</RToast.Description>}
              {t.actions && t.actions.length > 0 && (
                <div className={s.toastActions}>
                  {t.actions.map(a => (
                    <RToast.Action key={a.label} altText={a.label} asChild>
                      <Button
                        size="sm"
                        variant={a.variant ?? 'secondary'}
                        onClick={() => {
                          a.onClick()
                          dismiss(t.id)
                        }}
                      >
                        {a.label}
                      </Button>
                    </RToast.Action>
                  ))}
                </div>
              )}
            </div>
            <RToast.Close asChild>
              <IconButton label="关闭通知" size="sm" noTooltip className={s.toastClose}>
                <X />
              </IconButton>
            </RToast.Close>
            {hasActionTimer && <span className={s.toastProgress} aria-hidden />}
          </RToast.Root>
        )
      })}
      <RToast.Viewport className={s.toastViewport} />
    </RToast.Provider>
  )
}
