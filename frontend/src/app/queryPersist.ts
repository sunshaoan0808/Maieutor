import type { QueryClient, QueryKey } from '@tanstack/react-query'
import { captureApiSession } from '../services/sessionScope'

/**
 * Small, dependency-free persistence layer for read-only server state.
 *
 * Why not persist everything? React Query holds plenty of short-lived or
 * user-specific data (drafts, tutor sessions, auth-adjacent responses). Only
 * the stable, read-only lists that make the first screen useful are safe to
 * keep across a reload. Every entry below is a GET-backed query whose data is
 * revalidated in the background after hydration.
 */
interface WhitelistRule {
  prefix: readonly unknown[]
  reason: string
}

export const PERSISTED_QUERY_WHITELIST: readonly WhitelistRule[] = [
  // Today's overview: study minutes, due-review count, today's mission.
  { prefix: ['learning', 'dashboard'], reason: '今天首屏核心概况（只读）' },
  // Daily roadmap tasks, including the "auto" and explicit-limit variants.
  { prefix: ['goals', 'daily'], reason: '每日任务列表（只读，按日期/上限分 key）' },
  // Active goals list used by Today's project-progress card.
  { prefix: ['goals', 'active'], reason: '进行中目标列表（只读）' },
  // Due review queue used by Today's queue and review chips.
  { prefix: ['review', 'tasks'], reason: '到期复习任务列表（只读）' },
  // Course card on Today and the Courses page.
  { prefix: ['courses'], reason: '课程列表（只读）' },
  // Materials library list; the detail/reader payloads are deliberately not persisted.
  { prefix: ['materials'], reason: '资料列表（只读）' },
  // Goal context (~32KB). Hydrated for fast first paint, refreshed in the background.
  { prefix: ['agent', 'goal-context'], reason: '当前目标上下文（只读，paint 后加载）' },
]

export const QUERY_PERSIST_STORAGE_KEY = 'mnemox.query-cache.v1'
/** Same key as authStore's validated offline snapshot; read without importing authStore (cycle). */
const OFFLINE_SESSION_SNAPSHOT_KEY = 'mnemox.offline-session-user'
export const QUERY_PERSIST_SCHEMA_VERSION = 1
export const QUERY_PERSIST_TTL_MS = 24 * 60 * 60 * 1000
export const QUERY_PERSIST_MAX_ENTRY_BYTES = 256 * 1024
export const QUERY_PERSIST_MAX_TOTAL_BYTES = 2 * 1024 * 1024

export interface QueryPersistStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
  removeItem(key: string): void
}

export interface PersistedQueryEntry {
  key: unknown[]
  data: unknown
  updatedAt: number
  userId: number | null
}

interface PersistedQueryState {
  version: number
  savedAt: number
  entries: PersistedQueryEntry[]
}

export interface QueryPersistOptions {
  storage?: QueryPersistStorage | null
  now?: () => number
  ttlMs?: number
  maxEntryBytes?: number
  maxTotalBytes?: number
  getUserId?: () => number | null
}

interface ResolvedOptions {
  storage: QueryPersistStorage | null
  now: () => number
  ttlMs: number
  maxEntryBytes: number
  maxTotalBytes: number
  getUserId: () => number | null
}

const encoder = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null

function byteLength(value: string): number {
  return encoder ? encoder.encode(value).length : value.length
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isKeyPart(value: unknown): boolean {
  return typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean' || value === null
}

function isQueryKey(value: unknown): value is unknown[] {
  return Array.isArray(value) && value.every(isKeyPart)
}

function keyHash(key: readonly unknown[]): string {
  return JSON.stringify(key)
}

export function isPersistableQueryKey(key: readonly unknown[]): boolean {
  return PERSISTED_QUERY_WHITELIST.some(rule =>
    rule.prefix.every((part, index) => key[index] === part),
  )
}

function entrySize(entry: PersistedQueryEntry): number {
  try {
    return byteLength(JSON.stringify(entry))
  } catch {
    return Number.POSITIVE_INFINITY
  }
}

function readSnapshotUserId(storage: QueryPersistStorage): number | null {
  try {
    const raw = storage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    if (!isRecord(parsed)) return null
    const id = parsed.id
    return typeof id === 'number' && Number.isSafeInteger(id) && id > 0 ? id : null
  } catch {
    return null
  }
}

function resolveOptions(options: QueryPersistOptions): ResolvedOptions {
  let storage = options.storage
  if (storage === undefined) {
    try {
      storage = typeof window !== 'undefined' ? window.localStorage : null
    } catch {
      // Access to localStorage can throw in hardened/private contexts.
      storage = null
    }
  }
  const resolvedStorage = storage ?? null
  return {
    storage: resolvedStorage,
    now: options.now ?? (() => Date.now()),
    ttlMs: options.ttlMs ?? QUERY_PERSIST_TTL_MS,
    maxEntryBytes: options.maxEntryBytes ?? QUERY_PERSIST_MAX_ENTRY_BYTES,
    maxTotalBytes: options.maxTotalBytes ?? QUERY_PERSIST_MAX_TOTAL_BYTES,
    // On a hard reload checkAuth has not called setApiSessionUser yet, so fall
    // back to the validated offline snapshot's id to seed that user's cache.
    getUserId: options.getUserId ?? (() => (
      captureApiSession().userId
      ?? (resolvedStorage ? readSnapshotUserId(resolvedStorage) : null)
    )),
  }
}

function safeRemove(storage: QueryPersistStorage): void {
  try {
    storage.removeItem(QUERY_PERSIST_STORAGE_KEY)
  } catch {
    // Ignore storage failures; persistence is best-effort.
  }
}

function normalizeEntry(value: unknown): PersistedQueryEntry | null {
  if (!isRecord(value)) return null
  if (!isQueryKey(value.key)) return null
  if (!('data' in value)) return null
  if (typeof value.updatedAt !== 'number' || !Number.isFinite(value.updatedAt)) return null
  const userId = typeof value.userId === 'number' && Number.isFinite(value.userId) ? value.userId : null
  return { key: [...value.key], data: value.data, updatedAt: value.updatedAt, userId }
}

function isEntryForUser(entry: PersistedQueryEntry, userId: number | null): boolean {
  if (userId == null) return entry.userId == null
  return entry.userId === userId
}

function dedupeEntries(entries: PersistedQueryEntry[]): PersistedQueryEntry[] {
  const byKey = new Map<string, PersistedQueryEntry>()
  for (const entry of entries) {
    const hash = keyHash(entry.key)
    const existing = byKey.get(hash)
    if (!existing || entry.updatedAt >= existing.updatedAt) byKey.set(hash, entry)
  }
  return [...byKey.values()]
}

function serializeState(entries: PersistedQueryEntry[], now: number): string {
  const state: PersistedQueryState = {
    version: QUERY_PERSIST_SCHEMA_VERSION,
    savedAt: now,
    entries,
  }
  return JSON.stringify(state)
}

function stateSize(entries: PersistedQueryEntry[], now: number): number {
  try {
    return byteLength(serializeState(entries, now))
  } catch {
    return Number.POSITIVE_INFINITY
  }
}

function trimToLimits(
  entries: PersistedQueryEntry[],
  limits: ResolvedOptions,
  now: number,
): PersistedQueryEntry[] {
  let list = dedupeEntries(entries).filter(entry => (
    isPersistableQueryKey(entry.key) && entrySize(entry) <= limits.maxEntryBytes
  ))
  while (list.length > 0 && stateSize(list, now) > limits.maxTotalBytes) {
    let oldestIndex = 0
    for (let index = 1; index < list.length; index++) {
      if (list[index].updatedAt < list[oldestIndex].updatedAt) oldestIndex = index
    }
    list = list.filter((_, index) => index !== oldestIndex)
  }
  return list
}

function writeEntries(
  storage: QueryPersistStorage,
  entries: PersistedQueryEntry[],
  limits: ResolvedOptions,
  now: number,
): PersistedQueryEntry[] {
  const kept = trimToLimits(entries, limits, now)
  try {
    storage.setItem(QUERY_PERSIST_STORAGE_KEY, serializeState(kept, now))
  } catch {
    // Quota/private-mode failures must never break a query.
  }
  return kept
}

function readSnapshot(limits: ResolvedOptions): { entries: PersistedQueryEntry[]; dirty: boolean } {
  const storage = limits.storage
  if (!storage) return { entries: [], dirty: false }

  let raw: string | null
  try {
    raw = storage.getItem(QUERY_PERSIST_STORAGE_KEY)
  } catch {
    return { entries: [], dirty: false }
  }
  if (!raw) return { entries: [], dirty: false }

  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    safeRemove(storage)
    return { entries: [], dirty: false }
  }
  if (!isRecord(parsed)
    || parsed.version !== QUERY_PERSIST_SCHEMA_VERSION
    || !Array.isArray(parsed.entries)) {
    safeRemove(storage)
    return { entries: [], dirty: false }
  }

  const now = limits.now()
  const entries: PersistedQueryEntry[] = []
  let dirty = false
  for (const candidate of parsed.entries) {
    const entry = normalizeEntry(candidate)
    if (!entry
      || !isPersistableQueryKey(entry.key)
      || now - entry.updatedAt > limits.ttlMs
      || entrySize(entry) > limits.maxEntryBytes) {
      dirty = true
      continue
    }
    entries.push(entry)
  }
  const deduped = dedupeEntries(entries)
  const trimmed = trimToLimits(deduped, limits, now)
  if (trimmed.length !== deduped.length) dirty = true
  return { entries: trimmed, dirty }
}

/**
 * Synchronously seed unexpired whitelisted entries into a query client.
 * `updatedAt` is preserved so React Query can decide whether the hydrated
 * value is fresh (no request) or stale (show immediately, refetch behind it).
 *
 * The app does not call this eagerly at module load because App/AuthGate clear
 * the cache once before authentication resolves; instead
 * `installQueryPersistence` reads the same snapshot synchronously and seeds
 * each query right before its first fetch. This function remains available for
 * callers (and tests) that want an explicit synchronous hydrate.
 */
export function hydrateQueryClient(
  client: QueryClient,
  options: QueryPersistOptions = {},
): void {
  const limits = resolveOptions(options)
  if (!limits.storage) return
  const { entries, dirty } = readSnapshot(limits)
  const userId = limits.getUserId()
  const now = limits.now()
  for (const entry of entries) {
    if (!isEntryForUser(entry, userId)) continue
    if (now - entry.updatedAt > limits.ttlMs) continue
    client.setQueryData(entry.key as QueryKey, entry.data, { updatedAt: entry.updatedAt })
  }
  if (dirty) writeEntries(limits.storage, entries, limits, now)
}

const installed = new WeakMap<QueryClient, () => void>()

/**
 * Attach the persistence listener. Safe to call more than once for the same
 * client: the first call wins and later calls return the existing cleanup.
 */
export function installQueryPersistence(
  client: QueryClient,
  options: QueryPersistOptions = {},
): () => void {
  const existing = installed.get(client)
  if (existing) return existing

  const limits = resolveOptions(options)
  if (!limits.storage) {
    const noop = () => {}
    installed.set(client, noop)
    return noop
  }
  const storage = limits.storage

  const snapshot = readSnapshot(limits)
  let entries = snapshot.entries
  if (snapshot.dirty) {
    entries = writeEntries(storage, entries, limits, limits.now())
  }

  const pending = new Map<string, PersistedQueryEntry>()
  for (const entry of entries) pending.set(keyHash(entry.key), entry)

  const seed = (key: readonly unknown[], queryData: unknown): void => {
    if (!isQueryKey(key) || !isPersistableQueryKey(key)) return
    const hash = keyHash(key)
    const entry = pending.get(hash)
    if (!entry) return
    if (queryData !== undefined) {
      pending.delete(hash)
      return
    }
    if (!isEntryForUser(entry, limits.getUserId())) return
    if (limits.now() - entry.updatedAt > limits.ttlMs) {
      pending.delete(hash)
      return
    }
    pending.delete(hash)
    client.setQueryData(entry.key as QueryKey, entry.data, { updatedAt: entry.updatedAt })
  }

  const unsubscribe = client.getQueryCache().subscribe(event => {
    if (event.type === 'added') {
      seed(event.query.queryKey, event.query.state.data)
      return
    }

    if (event.type === 'removed') {
      const key = event.query.queryKey
      if (!isQueryKey(key) || !isPersistableQueryKey(key)) return
      const hash = keyHash(key)
      pending.delete(hash)
      const next = entries.filter(entry => keyHash(entry.key) !== hash)
      if (next.length !== entries.length) {
        entries = writeEntries(storage, next, limits, limits.now())
      }
      return
    }

    if (event.type !== 'updated') return
    const query = event.query
    if (!isQueryKey(query.queryKey) || !isPersistableQueryKey(query.queryKey)) return
    if (query.state.status !== 'success' || query.state.data === undefined) return

    const userId = limits.getUserId()
    const entry: PersistedQueryEntry = {
      key: [...query.queryKey],
      data: query.state.data,
      updatedAt: query.state.dataUpdatedAt || limits.now(),
      userId,
    }
    if (entrySize(entry) > limits.maxEntryBytes) return

    const hash = keyHash(entry.key)
    pending.delete(hash)
    let next = entries.filter(item => keyHash(item.key) !== hash)
    // Once we know who is signed in, keep only this account's snapshot so a
    // shared browser never hydrates another user's data.
    if (userId != null) next = next.filter(item => item.userId === userId)
    next.push(entry)
    entries = writeEntries(storage, next, limits, limits.now())
  })

  for (const query of client.getQueryCache().getAll()) {
    seed(query.queryKey, query.state.data)
  }

  const cleanup = () => {
    unsubscribe()
    installed.delete(client)
  }
  installed.set(client, cleanup)
  return cleanup
}
