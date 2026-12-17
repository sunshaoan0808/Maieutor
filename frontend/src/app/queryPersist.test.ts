import { QueryClient } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import { setApiSessionUser } from '../services/sessionScope'
import {
  QUERY_PERSIST_SCHEMA_VERSION,
  QUERY_PERSIST_STORAGE_KEY,
  QUERY_PERSIST_TTL_MS,
  hydrateQueryClient,
  installQueryPersistence,
  isPersistableQueryKey,
  type QueryPersistStorage,
} from './queryPersist'

const NOW = 1_760_000_000_000
const USER = 7

function memoryStorage(initial: Record<string, string> = {}) {
  const map = new Map(Object.entries(initial))
  const storage: QueryPersistStorage & { raw(): string | null } = {
    getItem: key => map.get(key) ?? null,
    setItem: (key, value) => { map.set(key, value) },
    removeItem: key => { map.delete(key) },
    raw: () => map.get(QUERY_PERSIST_STORAGE_KEY) ?? null,
  }
  return storage
}

function seedStorage(entries: Array<Record<string, unknown>>): QueryPersistStorage {
  return memoryStorage({
    [QUERY_PERSIST_STORAGE_KEY]: JSON.stringify({
      version: QUERY_PERSIST_SCHEMA_VERSION,
      savedAt: NOW,
      entries,
    }),
  })
}

function storedEntries(storage: QueryPersistStorage): Array<Record<string, unknown>> {
  const raw = storage.getItem(QUERY_PERSIST_STORAGE_KEY)
  if (!raw) return []
  return (JSON.parse(raw) as { entries?: Array<Record<string, unknown>> }).entries ?? []
}

function newClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } })
}

describe('queryPersist whitelist', () => {
  it('accepts stable read-only prefixes and rejects everything else', () => {
    expect(isPersistableQueryKey(['learning', 'dashboard'])).toBe(true)
    expect(isPersistableQueryKey(['goals', 'daily', '2026-01-01'])).toBe(true)
    expect(isPersistableQueryKey(['goals', 'daily', '2026-01-01', 5])).toBe(true)
    expect(isPersistableQueryKey(['goals', 'active'])).toBe(true)
    expect(isPersistableQueryKey(['review', 'tasks', 'due', 'all'])).toBe(true)
    expect(isPersistableQueryKey(['courses'])).toBe(true)
    expect(isPersistableQueryKey(['materials'])).toBe(true)
    expect(isPersistableQueryKey(['agent', 'goal-context', 'active'])).toBe(true)

    expect(isPersistableQueryKey(['agent', 'brief', false])).toBe(false)
    expect(isPersistableQueryKey(['review', 'summary'])).toBe(false)
    expect(isPersistableQueryKey(['plans', 'day', '2026-01-01'])).toBe(false)
  })
})

describe('queryPersist save and hydrate', () => {
  it('saves successful whitelisted queries with version, savedAt and updatedAt', () => {
    const storage = memoryStorage()
    const client = newClient()
    const cleanup = installQueryPersistence(client, { storage, now: () => NOW, getUserId: () => USER })

    client.setQueryData(['learning', 'dashboard'], { minutes: 25 }, { updatedAt: NOW - 5_000 })
    client.setQueryData(['agent', 'brief', false], { secret: true }, { updatedAt: NOW })

    const raw = storage.raw()!
    const state = JSON.parse(raw) as { version: number; savedAt: number; entries: unknown[] }
    expect(state.version).toBe(QUERY_PERSIST_SCHEMA_VERSION)
    expect(state.savedAt).toBe(NOW)
    expect(state.entries).toHaveLength(1)
    expect(state.entries[0]).toMatchObject({
      key: ['learning', 'dashboard'],
      data: { minutes: 25 },
      updatedAt: NOW - 5_000,
      userId: USER,
    })

    cleanup()
  })

  it('hydrates a fresh snapshot synchronously and preserves updatedAt for SWR', () => {
    const storage = seedStorage([
      { key: ['learning', 'dashboard'], data: { minutes: 25 }, updatedAt: NOW - 5_000, userId: USER },
      { key: ['review', 'tasks', 'due', 'all'], data: [], updatedAt: NOW - 10_000, userId: USER },
    ])
    const client = newClient()

    hydrateQueryClient(client, { storage, now: () => NOW, getUserId: () => USER })

    expect(client.getQueryData(['learning', 'dashboard'])).toEqual({ minutes: 25 })
    expect(client.getQueryState(['learning', 'dashboard'])?.dataUpdatedAt).toBe(NOW - 5_000)
    expect(client.getQueryData(['review', 'tasks', 'due', 'all'])).toEqual([])
  })

  it('seeds each whitelisted query before its first fetch without hydrating other users', () => {
    const storage = seedStorage([
      { key: ['learning', 'dashboard'], data: { owner: 'alice' }, updatedAt: NOW - 1_000, userId: 1 },
      { key: ['courses'], data: [{ id: 1 }], updatedAt: NOW - 1_000, userId: USER },
    ])
    const client = newClient()
    const cleanup = installQueryPersistence(client, { storage, now: () => NOW, getUserId: () => USER })

    const dashboard = client.getQueryCache().build(client, { queryKey: ['learning', 'dashboard'] })
    const courses = client.getQueryCache().build(client, { queryKey: ['courses'] })

    expect(dashboard.state.data).toBeUndefined()
    expect(courses.state.data).toEqual([{ id: 1 }])
    expect(courses.state.dataUpdatedAt).toBe(NOW - 1_000)

    cleanup()
  })

  it('seeds by the cached offline snapshot id before checkAuth sets the session user', () => {
    setApiSessionUser(null)
    const storage = memoryStorage({
      [QUERY_PERSIST_STORAGE_KEY]: JSON.stringify({
        version: QUERY_PERSIST_SCHEMA_VERSION,
        savedAt: NOW,
        entries: [
          { key: ['courses'], data: [{ id: 9 }], updatedAt: NOW - 1_000, userId: USER },
          { key: ['materials'], data: [{ id: 99 }], updatedAt: NOW - 1_000, userId: USER + 1 },
        ],
      }),
      'mnemox.offline-session-user': JSON.stringify({ id: USER, username: 'u', email: '', created_at: '2026-01-01' }),
    })
    const client = newClient()
    const cleanup = installQueryPersistence(client, { storage, now: () => NOW })

    const courses = client.getQueryCache().build(client, { queryKey: ['courses'] })
    const materials = client.getQueryCache().build(client, { queryKey: ['materials'] })

    expect(courses.state.data).toEqual([{ id: 9 }])
    expect(materials.state.data).toBeUndefined()
    cleanup()
    setApiSessionUser(null)
  })

  it('does not overwrite data that is already in the cache', () => {
    const storage = seedStorage([
      { key: ['learning', 'dashboard'], data: { stale: true }, updatedAt: NOW - 1_000, userId: USER },
    ])
    const client = newClient()
    client.setQueryData(['learning', 'dashboard'], { fresh: true })
    const cleanup = installQueryPersistence(client, { storage, now: () => NOW, getUserId: () => USER })

    expect(client.getQueryData(['learning', 'dashboard'])).toEqual({ fresh: true })
    cleanup()
  })
})

describe('queryPersist safety guards', () => {
  it('drops expired entries during hydrate and rewrites the snapshot', () => {
    const storage = seedStorage([
      { key: ['learning', 'dashboard'], data: { old: true }, updatedAt: NOW - QUERY_PERSIST_TTL_MS - 1, userId: USER },
      { key: ['courses'], data: [{ id: 2 }], updatedAt: NOW - 1_000, userId: USER },
    ])
    const client = newClient()

    hydrateQueryClient(client, { storage, now: () => NOW, getUserId: () => USER })

    expect(client.getQueryData(['learning', 'dashboard'])).toBeUndefined()
    expect(client.getQueryData(['courses'])).toEqual([{ id: 2 }])
    expect(storedEntries(storage).map(entry => entry.key)).toEqual([['courses']])
  })

  it('ignores corrupt storage without throwing and removes the bad payload', () => {
    const storage = memoryStorage({ [QUERY_PERSIST_STORAGE_KEY]: '{not json' })
    const client = newClient()

    expect(() => hydrateQueryClient(client, { storage, now: () => NOW, getUserId: () => USER })).not.toThrow()
    expect(client.getQueryData(['learning', 'dashboard'])).toBeUndefined()
    expect(storage.raw()).toBeNull()

    const other = memoryStorage({ [QUERY_PERSIST_STORAGE_KEY]: JSON.stringify({ version: 999, entries: [] }) })
    expect(() => installQueryPersistence(newClient(), { storage: other, now: () => NOW })).not.toThrow()
    expect(other.raw()).toBeNull()
  })

  it('skips oversized single entries and keeps the total snapshot under the limit', () => {
    const storage = memoryStorage()
    const client = newClient()
    const cleanup = installQueryPersistence(client, {
      storage,
      now: () => NOW,
      getUserId: () => USER,
      maxEntryBytes: 220,
      maxTotalBytes: 420,
    })

    client.setQueryData(['learning', 'dashboard'], { blob: 'x'.repeat(400) }, { updatedAt: NOW })
    expect(storedEntries(storage)).toHaveLength(0)

    client.setQueryData(['courses'], { blob: 'a'.repeat(80) }, { updatedAt: NOW - 3_000 })
    client.setQueryData(['materials'], { blob: 'b'.repeat(80) }, { updatedAt: NOW - 2_000 })
    client.setQueryData(['review', 'tasks', 'due', 'all'], { blob: 'c'.repeat(80) }, { updatedAt: NOW - 1_000 })

    const raw = storage.raw()!
    expect(raw.length).toBeLessThanOrEqual(420)
    expect(JSON.parse(raw).entries.length).toBeLessThan(3)
    expect(JSON.parse(raw).entries.at(-1).key).toEqual(['review', 'tasks', 'due', 'all'])
    cleanup()
  })

  it('does not throw when storage is unavailable or rejects writes', () => {
    const throwing: QueryPersistStorage = {
      getItem: () => { throw new Error('blocked') },
      setItem: () => { throw new Error('quota') },
      removeItem: () => { throw new Error('blocked') },
    }
    const client = newClient()

    expect(() => hydrateQueryClient(client, { storage: throwing, now: () => NOW })).not.toThrow()
    const cleanup = installQueryPersistence(client, { storage: throwing, now: () => NOW, getUserId: () => USER })
    expect(() => client.setQueryData(['learning', 'dashboard'], { ok: true }, { updatedAt: NOW })).not.toThrow()
    cleanup()
  })

  it('is idempotent for the same query client', () => {
    const storage = memoryStorage()
    const client = newClient()
    const first = installQueryPersistence(client, { storage, now: () => NOW, getUserId: () => USER })
    const second = installQueryPersistence(client, { storage, now: () => NOW, getUserId: () => USER })

    expect(second).toBe(first)
    client.setQueryData(['learning', 'dashboard'], { minutes: 10 }, { updatedAt: NOW })
    expect(storedEntries(storage)).toHaveLength(1)
    first()
  })
})

describe('queryPersist cleanup', () => {
  it('removes persisted entries when a query is removed or the cache is cleared', () => {
    const storage = memoryStorage()
    const client = newClient()
    const cleanup = installQueryPersistence(client, { storage, now: () => NOW, getUserId: () => USER })

    client.setQueryData(['learning', 'dashboard'], { minutes: 10 }, { updatedAt: NOW })
    client.setQueryData(['goals', 'daily', '2026-01-01'], [], { updatedAt: NOW })
    expect(storedEntries(storage)).toHaveLength(2)

    client.removeQueries({ queryKey: ['learning', 'dashboard'] })
    expect(storedEntries(storage).map(entry => entry.key)).toEqual([['goals', 'daily', '2026-01-01']])

    client.clear()
    expect(storedEntries(storage)).toHaveLength(0)
    cleanup()
  })

  it('never rehydrates an entry that was cleared', () => {
    const storage = memoryStorage()
    const client = newClient()
    const cleanup = installQueryPersistence(client, { storage, now: () => NOW, getUserId: () => USER })

    client.setQueryData(['courses'], [{ id: 1 }], { updatedAt: NOW })
    client.clear()
    client.getQueryCache().build(client, { queryKey: ['courses'] })

    expect(client.getQueryData(['courses'])).toBeUndefined()
    expect(storedEntries(storage)).toHaveLength(0)
    cleanup()
  })
})
