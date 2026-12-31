import { useSyncExternalStore } from 'react'
import type { SyncState } from './SyncEngine'

interface SyncControl {
  getSnapshot: () => SyncState
  subscribe: (listener: () => void) => () => void
  start: (isAuthenticated?: boolean) => void
  stop: () => void
  syncAll: (options?: { retryFailed?: boolean }) => Promise<void>
}

const initialState = (): SyncState => ({
  status: 'idle',
  online: typeof navigator === 'undefined' ? true : navigator.onLine,
  failedCount: 0,
  conflictCount: 0,
})

let state: SyncState = initialState()
let engine: SyncControl | null = null
const listeners = new Set<() => void>()

function emit() {
  listeners.forEach(listener => listener())
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function registerSyncEngine(next: SyncControl) {
  if (engine === next) {
    state = next.getSnapshot()
    emit()
    return
  }
  engine = next
  state = next.getSnapshot()
  next.subscribe(() => {
    state = next.getSnapshot()
    emit()
  })
  emit()
}

export function useSyncStatus(): SyncState {
  return useSyncExternalStore(subscribe, () => state, () => state)
}

export function requestSyncStop() {
  if (engine) {
    engine.stop()
  } else {
    state = initialState()
    emit()
  }
}

export function requestSyncAll(options: { retryFailed?: boolean } = {}) {
  if (engine) {
    void engine.syncAll(options).catch(() => {})
    return
  }
  void import('./lazyRuntime')
    .then(async runtime => {
      await runtime.startSyncRuntime()
      if (engine) await engine.syncAll(options)
    })
    .catch(() => {})
}
