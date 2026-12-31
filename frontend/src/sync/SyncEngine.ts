import { registerSyncEngine } from './syncBridge'
import { db as activeDb, type ModuleName, type QueuedOperation } from '../db/studyDb'
import { isNetworkOnline } from '../services/apiClient'
import { claimOperation, DeferredDependencyError, deleteLocalGoalChildren } from './enqueueOperation'
import { LOCAL_SYNC_NEEDED } from './syncEvents'
import { notifyTaskCompleted } from '../services/dailyFeedbackApi'
import { invalidateToday } from '../app/queryClient'
import {
  acknowledgeOperation,
  clearSyncCapabilitiesCache,
  serverMeta,
  serverVersion,
  type PushResult,
  type ServerEntity,
} from './syncProtocol'

// ── Adapter interface ──

export interface ModuleSyncAdapter {
  module: ModuleName
  pushCreate(op: QueuedOperation): Promise<PushResult | void>
  pushUpdate(op: QueuedOperation): Promise<PushResult | void>
  pushDelete(op: QueuedOperation): Promise<void>
  pushReview?(op: QueuedOperation): Promise<PushResult>
  pullAll(): Promise<void>
  getServerData?(op: QueuedOperation): Promise<Record<string, unknown>>
  mapServer?(server: ServerEntity): Record<string, unknown>
}

// ── Sync status ──

export type SyncStatusValue = 'idle' | 'syncing' | 'offline' | 'error'

export interface SyncState {
  status: SyncStatusValue
  online: boolean
  failedCount: number
  conflictCount: number
  lastError?: string
}

interface SyncOptions {
  retryFailed?: boolean
}

type Listener = () => void

// ── SyncEngine ──

export class SyncEngine {
  private adapters = new Map<ModuleName, ModuleSyncAdapter>()
  private listeners = new Set<Listener>()
  private state: SyncState = { status: 'idle', online: navigator.onLine, failedCount: 0, conflictCount: 0 }
  private intervalId: ReturnType<typeof setInterval> | null = null
  private localSyncTimerId: ReturnType<typeof setTimeout> | null = null
  private started = false
  private readonly syncIntervalMs = 5 * 60_000
  private readonly focusSyncCooldownMs = 45_000
  private readonly localSyncDebounceMs = 150
  private lastSyncCompletedAt = 0
  private currentSyncPromise: Promise<void> | null = null
  private followUpRequested = false
  private followUpOptions: SyncOptions = {}
  private authenticated = false
  private generation = 0
  private stopController = new AbortController()

  private isActive(generation: number): boolean {
    return this.authenticated && generation === this.generation
  }

  // ── Registration ──

  registerAdapter(adapter: ModuleSyncAdapter) {
    this.adapters.set(adapter.module, adapter)
  }

  // ── Lifecycle ──

  private startTimer() {
    if (!this.authenticated || document.visibilityState === 'hidden' || this.intervalId) return
    this.intervalId = window.setInterval(() => {
      void this.syncAll()
    }, this.syncIntervalMs)
  }

  private stopTimer() {
    if (this.intervalId) {
      window.clearInterval(this.intervalId)
      this.intervalId = null
    }
  }

  private handleVisibility = () => {
    if (!this.authenticated) return
    if (document.visibilityState === 'hidden') {
      this.stopTimer()
    } else {
      this.startTimer()
      void this.syncAll()
    }
  }

  private handleFocus = () => {
    if (!this.authenticated || document.visibilityState === 'hidden') return
    if (this.currentSyncPromise) return
    if (this.lastSyncCompletedAt > 0 && Date.now() - this.lastSyncCompletedAt < this.focusSyncCooldownMs) {
      return
    }
    void this.syncAll()
  }

  private clearLocalSyncTimer() {
    if (this.localSyncTimerId !== null) {
      window.clearTimeout(this.localSyncTimerId)
      this.localSyncTimerId = null
    }
  }

  private handleLocalSyncNeeded = () => {
    if (!this.authenticated) return
    this.clearLocalSyncTimer()
    this.localSyncTimerId = window.setTimeout(() => {
      this.localSyncTimerId = null
      if (this.authenticated) void this.syncAll()
    }, this.localSyncDebounceMs)
  }

  start(isAuthenticated = true) {
    this.authenticated = isAuthenticated
    if (!this.authenticated) {
      this.stop()
      return
    }
    if (this.started) return
    this.started = true
    this.stopController = new AbortController()
    window.addEventListener('online', this.handleOnline)
    window.addEventListener('offline', this.handleOffline)
    window.addEventListener('focus', this.handleFocus)
    window.addEventListener(LOCAL_SYNC_NEEDED, this.handleLocalSyncNeeded)
    document.addEventListener('visibilitychange', this.handleVisibility)
    this.state.online = navigator.onLine
    if (!navigator.onLine) this.setState({ status: 'offline', online: false })
    this.startTimer()
    if (document.visibilityState !== 'hidden') void this.syncAll()
  }

  stop() {
    this.authenticated = false
    this.started = false
    this.lastSyncCompletedAt = 0
    ++this.generation
    this.followUpRequested = false
    this.followUpOptions = {}
    this.clearLocalSyncTimer()
    clearSyncCapabilitiesCache()
    this.stopController.abort()
    window.removeEventListener('online', this.handleOnline)
    window.removeEventListener('offline', this.handleOffline)
    window.removeEventListener('focus', this.handleFocus)
    window.removeEventListener(LOCAL_SYNC_NEEDED, this.handleLocalSyncNeeded)
    document.removeEventListener('visibilitychange', this.handleVisibility)
    this.stopTimer()
    this.setState({ status: 'idle', online: navigator.onLine, failedCount: 0, conflictCount: 0, lastError: undefined })
  }

  // ── Public API ──

  private mergeSyncOptions(base: SyncOptions, incoming: SyncOptions): SyncOptions {
    return {
      retryFailed: Boolean(base.retryFailed || incoming.retryFailed),
    }
  }

  async syncAll(options: SyncOptions = {}) {
    this.clearLocalSyncTimer()
    if (this.currentSyncPromise) {
      this.followUpRequested = true
      this.followUpOptions = this.mergeSyncOptions(this.followUpOptions, options)
      await this.currentSyncPromise
      return
    }
    this.followUpRequested = false
    this.followUpOptions = {}
    const syncPromise = this.drainSyncRequests(options)
    this.currentSyncPromise = syncPromise
    try {
      await syncPromise
    } finally {
      if (this.currentSyncPromise === syncPromise) {
        this.currentSyncPromise = null
      }
    }
  }

  private async drainSyncRequests(options: SyncOptions) {
    let nextOptions = options
    while (true) {
      await this.runSync(nextOptions)
      if (!this.followUpRequested) break
      this.followUpRequested = false
      nextOptions = this.followUpOptions
      this.followUpOptions = {}
    }
  }

  private async runSync(options: SyncOptions = {}) {
    const generation = this.generation
    if (!this.authenticated) {
      this.setState({ status: 'idle', online: navigator.onLine, failedCount: 0, conflictCount: 0, lastError: undefined })
      return
    }
    // navigator describes connectivity; a previous backend outage must not disable probes forever.
    if (!navigator.onLine) {
      this.setState({ status: 'offline', online: false })
      return
    }

    this.setState({ status: 'syncing', online: true })

    try {
      const failedCount = await this.processQueue(options, generation)
      if (!this.isActive(generation)) return
      let pullFailed = false
      // Pull latest from server — each adapter is isolated so one failure won't block others
      for (const adapter of this.adapters.values()) {
        if (!this.isActive(generation)) return
        try {
          await adapter.pullAll()
        } catch (e) {
          const status = e && typeof e === 'object' ? (e as { status?: number }).status : undefined
          if (status === 401 || status === 403) throw e
          pullFailed = true
          console.warn(`[SyncEngine] pullAll failed for module=${adapter.module}`, e)
        }
      }
      if (!this.isActive(generation)) return
      const conflictCount = await this.countConflicts()
      if (!this.isActive(generation)) return
      if (pullFailed) {
        this.setState({ status: isNetworkOnline() ? 'error' : 'offline', online: isNetworkOnline(), failedCount, conflictCount, lastError: '云端数据拉取失败，将自动重试' })
      } else if (failedCount > 0) {
        this.setState({
          status: 'error',
          online: true,
          failedCount,
          conflictCount,
          lastError: `${failedCount} 个本地改动同步失败，点击重试`,
        })
      } else if (conflictCount > 0) {
        this.setState({
          status: 'idle',
          online: true,
          failedCount: 0,
          conflictCount,
          lastError: undefined,
        })
      } else {
        this.lastSyncCompletedAt = Date.now()
        this.setState({ status: 'idle', online: true, failedCount: 0, conflictCount: 0, lastError: undefined })
      }
    } catch (e) {
      if (!this.isActive(generation)) return
      const status = e && typeof e === 'object' ? (e as { status?: number }).status : undefined
      if (status === 401 || status === 403) {
        this.followUpRequested = false
        this.followUpOptions = {}
      }
      const message = this.formatError(e)
      if (!isNetworkOnline()) {
        this.setState({ status: 'offline', online: false, lastError: message })
      } else {
        this.setState({ status: 'error', online: this.state.online, lastError: message })
      }
    }
  }

  async retryFailed() {
    await this.syncAll({ retryFailed: true })
  }

  /**
   * Resolve a concurrent edit deliberately. "keep_local" re-queues the
   * current local record after acknowledging the server version; "use_server"
   * drops only the unsynced local edit and refreshes from the adapter.
   */
  async resolveConflict(module: ModuleName, localId: string, strategy: 'keep_local' | 'use_server'): Promise<void> {
    const db = activeDb
    const generation = this.generation
    if (!this.isActive(generation)) throw new Error('请先登录')
    const table = db.table(module)
    const record = await table.get(localId) as Record<string, unknown> | undefined
    if (!record || record._syncStatus !== 'conflicted') throw new Error('这条同步冲突已不存在，请刷新后重试')
    const adapter = this.adapters.get(module)
    if (!adapter) throw new Error(`未注册同步适配器: ${module}`)
    let remote = this.parseConflictServerData(record._conflictServerData)
    if (strategy === 'use_server') {
      if (!adapter.getServerData) throw new Error('无法取得云端版本')
      remote = await adapter.getServerData({
        module, localId, opType: 'update', payload: '{}', createdAt: '', serverId: record._serverId as number,
      })
    }
    if (!remote || !this.isActive(generation)) throw new Error('无法确认当前会话或云端版本，请重试')
    const server = remote as unknown as ServerEntity
    const deleted = remote.__deleted === true
    if (!deleted && !serverVersion(server)) throw new Error('云端版本未知，请先升级服务器并刷新冲突')
    await db.transaction('rw', db.tables, async () => {
      const current = await table.get(localId)
      if (!current || current._syncStatus !== 'conflicted' || current._conflictAt !== record._conflictAt
        || current._localRevision !== record._localRevision) throw new Error('冲突已变化，请刷新后重试')
      if (module === 'goals' && deleted && (strategy === 'use_server' || record._conflictOpType === 'delete')) {
        await deleteLocalGoalChildren(localId, Number(record._serverId), db)
      }
      const queuedReview = record._conflictOpType === 'review'
        ? (await db.opQueue.where({ module, localId }).toArray()).find(op => op.opType === 'review') : undefined
      if (queuedReview && strategy === 'keep_local' && deleted) {
        throw new Error('云端卡片已删除，无法追加复习；请先备份本机内容或采用云端结果')
      }
      await db.opQueue.where({ module, localId }).delete()
      if (strategy === 'use_server') {
        if (deleted) await table.delete(localId)
        else await table.update(localId, {
          ...adapter.mapServer?.(server), ...serverMeta(server), _syncStatus: 'synced',
          _conflictAt: null, _conflictServerData: null, _conflictOpType: null, _syncError: null, _syncFailedAt: null,
        })
        return
      }
      const wantsDelete = record._conflictOpType === 'delete'
      if (deleted && wantsDelete) { await table.delete(localId); return }
      const type = queuedReview ? 'review' : wantsDelete ? 'delete' : deleted ? 'create' : 'update'
      const now = new Date().toISOString()
      await table.update(localId, {
        _serverId: deleted ? null : record._serverId, _serverVersion: deleted ? null : server.sync_version,
        _syncStatus: type === 'delete' ? 'pending_delete' : type === 'create' ? 'pending_create' : 'pending_update',
        _updatedAt: now, _localRevision: Number(record._localRevision ?? 0) + 1,
        _conflictAt: null, _conflictServerData: null, _conflictOpType: null, _syncError: null, _syncFailedAt: null,
      })
      await db.opQueue.add({
        module, localId, opType: type, payload: queuedReview
          ? JSON.stringify({ ...JSON.parse(queuedReview.payload), reviewed_at: now }) : JSON.stringify(record), createdAt: now,
        operationId: crypto.randomUUID(), claimedAt: null,
      })
    })
    if (!this.isActive(generation)) return
    await this.refreshConflictCount()
    if (strategy === 'keep_local' && this.isActive(generation)) await this.syncAll()
  }

  getSnapshot = (): SyncState => this.state

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  // ── Queue processing ──

  private async processQueue(options: SyncOptions, generation: number): Promise<number> {
    const db = activeDb
    const snapshot = await db.opQueue.orderBy('id').toArray()
    for (const row of snapshot) {
      if (!this.isActive(generation)) return 0
      let op = await db.opQueue.get(row.id!)
      if (!op || op.legacyUncertain || (op.failedAt && !options.retryFailed)) continue
      const adapter = this.adapters.get(op.module)
      if (!adapter) {
        await this.markOperationFailed(op, `未注册同步适配器: ${op.module}`, 0)
        continue
      }
      for (let attempt = 1; attempt <= 5; attempt++) {
        if (!this.isActive(generation)) return 0
        try {
          const claimed = await claimOperation(op.id!, db)
          if (!claimed) break // failed/conflicted predecessor or cancelled unsent work
          op = claimed
          if (!this.isActive(generation)) return 0
          let result: PushResult | void
          if (op.opType === 'create') result = await adapter.pushCreate(op)
          else if (op.opType === 'update') result = await adapter.pushUpdate(op)
          else if (op.opType === 'review') {
            if (!adapter.pushReview) throw new Error('此模块不支持离线复习')
            result = await adapter.pushReview(op)
          }
          else result = await adapter.pushDelete(op)
          if (!this.isActive(generation)) return 0
          await acknowledgeOperation(op, result, adapter.mapServer, db)
          if (op.module === 'goalTasks' && result?.server.status === 'completed') {
            void invalidateToday()
            notifyTaskCompleted()
          }
          break
        } catch (error) {
          if (!this.isActive(generation)) return 0
          if (error instanceof DeferredDependencyError || (error && typeof error === 'object' && (error as { deferred?: boolean }).deferred === true)) {
            break
          }
          const { status, code } = (error && typeof error === 'object' ? error : {}) as { status?: number; code?: string }
          if (status === 401 || status === 403) {
            throw error
          }
          if (code === 'SYNC_CONFLICT' || status === 412 || (status === 404 && ['update', 'review'].includes(op.opType))) {
            // Keep the immutable operation and all later intent until the user
            // explicitly chooses. A failed preview fetch must not discard either.
            try {
              const remote = await adapter.getServerData?.(op)
              if (!remote) throw new Error('无法取得云端冲突版本，请重试')
              if (!this.isActive(generation)) return 0
              await this.markOperationConflicted(op, remote)
            } catch (previewError) {
              if (!this.isActive(generation)) return 0
              const previewStatus = previewError && typeof previewError === 'object' ? (previewError as { status?: number }).status : undefined
              if (previewStatus === 401 || previewStatus === 403) throw previewError
              await this.markOperationFailed(op, this.formatError(previewError), attempt)
            }
            break
          }
          if (!isNetworkOnline()) throw error
          if (status === 429 && attempt === 5) {
            // Keep the operation queued, not permanently failed. The periodic
            // sync loop will retry after the server rate window passes.
            await this.waitForRetry(60_000)
            break
          }
          if (attempt === 5 || (status !== undefined && status >= 400 && status < 500 && status !== 429)) {
            await this.markOperationFailed(op, this.formatError(error), attempt)
            break
          }
          await this.waitForRetry(Math.min(1000 * 2 ** (attempt - 1), 60_000))
        }
      }
    }
    return (await db.opQueue.toArray()).filter(op => op.failedAt || op.legacyUncertain).length
  }

  private async markOperationFailed(op: QueuedOperation, message: string, attempts: number) {
    const db = activeDb
    await db.transaction('rw', db.table(op.module), db.opQueue, async () => {
      const current = await db.opQueue.get(op.id!)
      if (!current || current.operationId !== op.operationId) return
      const failedAt = new Date().toISOString()
      await db.opQueue.update(op.id!, { attempts: (current.attempts || 0) + attempts, lastError: message, failedAt })
      const table = db.table(op.module)
      const local = await table.get(op.localId)
      if (local) await table.update(op.localId, {
        _syncStatus: ['pending_delete', 'conflicted'].includes(local._syncStatus) ? local._syncStatus : 'sync_failed',
        _syncError: message, _syncFailedAt: failedAt,
      })
    })
  }

  private async markOperationConflicted(op: QueuedOperation, serverData: unknown) {
    const db = activeDb
    await db.transaction('rw', db.table(op.module), db.opQueue, async () => {
      const current = await db.opQueue.get(op.id!)
      if (!current || current.operationId !== op.operationId) return
      const all = await db.opQueue.where({ module: op.module, localId: op.localId }).sortBy('id')
      await db.table(op.module).update(op.localId, {
        _conflictAt: new Date().toISOString(), _conflictServerData: JSON.stringify(serverData),
        _conflictOpType: all[all.length - 1]?.opType ?? op.opType,
        _syncStatus: 'conflicted', _syncError: null, _syncFailedAt: null,
      })
    })
  }

  private formatError(error: unknown): string {
    if (error instanceof Error) return error.message
    if (typeof error === 'string') return error
    return '同步失败'
  }

  private parseConflictServerData(value: unknown): Record<string, unknown> | null {
    if (typeof value !== 'string' || !value) return null
    try {
      const parsed = JSON.parse(value)
      return parsed && typeof parsed === 'object' ? parsed as Record<string, unknown> : null
    } catch {
      return null
    }
  }

  private async countConflicts(): Promise<number> {
    const db = activeDb
    let count = 0
    const modules: ModuleName[] = ['notes', 'goals', 'goalTasks', 'ankiCards', 'wrongQuestions']
    for (const module of modules) {
      const table = db.table?.(module)
      // The isolated engine test intentionally supplies only the queue mock.
      if (!table?.toArray) continue
      const rows = await table.toArray() as Array<{ _syncStatus?: string }>
      count += rows.filter((row) => row._syncStatus === 'conflicted').length
    }
    return count
  }

  private async refreshConflictCount() {
    this.setState({ conflictCount: await this.countConflicts() })
  }

  private waitForRetry(delay: number): Promise<void> {
    const signal = this.stopController.signal
    return new Promise((resolve) => {
      const finish = () => {
        clearTimeout(timer)
        signal.removeEventListener('abort', finish)
        resolve()
      }
      const timer = setTimeout(finish, delay)
      signal.addEventListener('abort', finish, { once: true })
      if (signal.aborted) finish()
    })
  }

  // ── Internal ──

  private handleOnline = () => {
    this.setState({ status: 'idle', online: true })
    if (this.authenticated) {
      void this.syncAll()
    }
  }

  private handleOffline = () => {
    this.setState({ status: 'offline', online: false })
  }

  private setState(next: Partial<SyncState>) {
    const prev = this.state
    this.state = { ...prev, ...next }
    if (
      prev.status !== this.state.status ||
      prev.online !== this.state.online ||
      prev.failedCount !== this.state.failedCount ||
      prev.conflictCount !== this.state.conflictCount ||
      prev.lastError !== this.state.lastError
    ) {
      this.listeners.forEach((l) => l())
    }
  }
}

export const syncEngine = new SyncEngine()
registerSyncEngine(syncEngine)
