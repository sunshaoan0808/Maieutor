import { create } from 'zustand'

/*
 * The coach orb: a small floating companion that speaks the coach's important
 * notifications and opens a quick chat. Pages tell it what the learner is
 * looking at (context); notification sources ask it to say something.
 */

const ENABLED_KEY = 'mx_orb_enabled'
const POSITION_KEY = 'mx_orb_position'
const SAID_KEY = (userId: number) => `mx_orb_said:${userId}`
const MAX_SAID = 200

interface UtteranceContent {
  title: string
  body: string
  route: string | null
  actionLabel: string | null
}

/** A learning prompt with the action appropriate to its source. */
export type Utterance = UtteranceContent & (
  | { kind: 'coach'; nudgeId: string }
  | { kind: 'review'; notificationId: number; expiresAt: number }
  | { kind: 'day_completion'; day: string; expiresAt: number; openSummary: () => void }
)

function utteranceId(u: Utterance): string {
  if (u.kind === 'coach') return u.nudgeId
  if (u.kind === 'review') return `review:${u.notificationId}`
  return `day:${u.day}`
}

/** Which edge the orb sits on, and how far down (0 = top, 1 = bottom of the free space). */
export interface OrbPosition {
  side: 'left' | 'right'
  y: number
}

const DEFAULT_POSITION: OrbPosition = { side: 'right', y: 1 }

function readEnabled(): boolean {
  try { return localStorage.getItem(ENABLED_KEY) !== 'false' } catch { return true }
}

/** Nudges this account has already heard, across reloads, newest first. */
function readSaid(userId: number): string[] {
  try {
    const value = JSON.parse(localStorage.getItem(SAID_KEY(userId)) || '[]')
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string').slice(0, MAX_SAID) : []
  } catch { return [] }
}

function writeSaid(userId: number, ids: string[]) {
  try { localStorage.setItem(SAID_KEY(userId), JSON.stringify(ids.slice(0, MAX_SAID))) } catch { /* memory only */ }
}

function rememberSaid(userId: number | null, said: string[], nudgeId: string): string[] {
  if (said.includes(nudgeId)) return said
  const next = [nudgeId, ...said].slice(0, MAX_SAID)
  if (userId !== null) writeSaid(userId, next)
  return next
}

function parsePosition(raw: string | null): OrbPosition | null {
  try {
    const value = JSON.parse(raw || 'null') as Partial<OrbPosition> | null
    if (value && (value.side === 'left' || value.side === 'right') && typeof value.y === 'number' && value.y >= 0 && value.y <= 1) {
      return { side: value.side, y: value.y }
    }
  } catch { /* ignore a malformed value from an older build */ }
  return null
}

function readPosition(): OrbPosition {
  try { return parsePosition(localStorage.getItem(POSITION_KEY)) ?? DEFAULT_POSITION } catch { return DEFAULT_POSITION }
}

interface CompanionState {
  enabled: boolean
  open: boolean
  context: string | null
  speech: Utterance | null
  /** Important nudges that arrived while another bubble/chat was already active. */
  queue: Utterance[]
  /** The signed-in account; set by the orb. Nudges said to it are remembered across reloads. */
  userId: number | null
  /** Already accepted by the orb (the live presenter and bell feed can report the same nudge). */
  said: string[]
  position: OrbPosition
  setUser: (id: number | null) => void
  setEnabled: (v: boolean) => void
  setOpen: (v: boolean) => void
  setContext: (v: string | null) => void
  /** Returns false when the orb is disabled or the prompt belongs to a different account. */
  say: (u: Utterance, ownerId?: number) => boolean
  /** Consume the current bubble; the next queued nudge is shown immediately when chat is closed. */
  hush: () => void
  setPosition: (p: OrbPosition) => void
  /** Open the chat about something specific, e.g. the nudge in the bubble. */
  askAbout: (topic: string) => void
}

export const useCompanion = create<CompanionState>((set, get) => ({
  enabled: readEnabled(),
  open: false,
  context: null,
  speech: null,
  queue: [],
  userId: null,
  said: [],
  position: readPosition(),
  // Pages own the context, so switching accounts leaves it alone; presentation state must never cross accounts.
  setUser: id => {
    if (get().userId === id) return
    set({ userId: id, said: id === null ? [] : readSaid(id), speech: null, queue: [], open: false })
  },
  setEnabled: v => {
    try { localStorage.setItem(ENABLED_KEY, String(v)) } catch { /* session only */ }
    set({ enabled: v, ...(v ? {} : { open: false, speech: null, queue: [] }) })
  },
  setOpen: v => {
    const state = get()
    if (v) {
      // Clicking the orb while it is speaking counts as consuming that bubble. Queued nudges wait until chat closes.
      set({ open: true, speech: null })
      return
    }
    if (!state.open || state.speech || state.queue.length === 0) {
      set({ open: false })
      return
    }
    const [next, ...queue] = state.queue
    set({ open: false, speech: next, queue })
  },
  setContext: v => set({ context: v }),
  say: (u, ownerId) => {
    const { enabled, open, speech, queue, said, userId } = get()
    if (!enabled || (ownerId !== undefined && userId !== ownerId)) return false
    const id = utteranceId(u)
    if (said.includes(id) || (speech && utteranceId(speech) === id) || queue.some(item => utteranceId(item) === id)) return true
    const remembered = rememberSaid(userId, said, id)
    if (open || speech) {
      set({ queue: [...queue, u], said: remembered })
      return true
    }
    set({ speech: u, said: remembered })
    return true
  },
  hush: () => {
    const { open, queue } = get()
    if (open || queue.length === 0) {
      set({ speech: null })
      return
    }
    const [next, ...rest] = queue
    set({ speech: next, queue: rest })
  },
  setPosition: p => {
    try { localStorage.setItem(POSITION_KEY, JSON.stringify(p)) } catch { /* session only */ }
    set({ position: p })
  },
  // The current bubble is consumed by this explicit action. Other queued nudges wait until chat closes.
  askAbout: topic => set({ open: true, speech: null, context: topic }),
}))

/** Keep simple device-level orb preferences in sync across tabs. */
export function syncCompanionAcrossTabs(): () => void {
  const onStorage = (e: StorageEvent) => {
    if (e.key === ENABLED_KEY) {
      const enabled = e.newValue !== 'false'
      useCompanion.setState({ enabled, ...(enabled ? {} : { open: false, speech: null, queue: [] }) })
    }
    if (e.key === POSITION_KEY) {
      const position = parsePosition(e.newValue)
      if (position) useCompanion.setState({ position })
    }
  }
  window.addEventListener('storage', onStorage)
  return () => window.removeEventListener('storage', onStorage)
}
