import { create } from 'zustand'

export interface UploadJob {
  id: string
  name: string
  state: 'uploading' | 'failed'
  error?: string
  kind?: 'file' | 'archive'
  file?: File
  relativePath?: string
  baseFolder?: string
  syncToRag?: boolean
}

export interface FailedUploadItem {
  id: string
  name: string
  error: string
  kind: 'file' | 'archive' | 'asset'
  file: File
  relativePath: string
  baseFolder: string
  syncToRag: boolean
  docId?: number
  relFromDoc?: string
}

export interface SkippedUploadItem {
  name: string
  reason: string
}

export interface UploadBatchProgress {
  active: boolean
  total: number
  done: number
  created: number
  duplicates: number
  skipped: number
  failed: number
  currentName: string
  failedItems: FailedUploadItem[]
  skippedItems?: SkippedUploadItem[]
  cancelled?: boolean
  phase?: 'uploading' | 'assets' | 'done' | 'cancelled'
  finishedAt?: number | null
}

// Keep sequence & abort controllers outside Zustand state so allocating IDs
// for hundreds of queued files never triggers reactive store updates.
let nextSeq = 0
let activeBatchRunId = 0
let activeBatchController: AbortController | null = null
const singleUploadControllers = new Map<string, AbortController>()

interface MaterialUploadState {
  uploads: UploadJob[]
  uploadBatch: UploadBatchProgress | null
  allocId: () => string
  addUploads: (jobs: UploadJob[]) => void
  removeUpload: (id: string) => void
  markUploadFailed: (id: string, error: string) => void
  dismissUpload: (id: string) => void
  registerUploadController: (id: string, controller: AbortController) => void
  unregisterUploadController: (id: string) => void
  cancelUpload: (id: string) => void
  beginBatchRun: () => { runId: number; controller: AbortController }
  isBatchRunCurrent: (runId: number) => boolean
  finishBatchRun: (runId: number) => void
  cancelActiveBatch: () => void
  setUploadBatch: (batch: UploadBatchProgress | null) => void
  removeBatchFailedItem: (id: string) => void
  dismissUploadBatch: () => void
  reset: () => void
}

export const useMaterialUploadStore = create<MaterialUploadState>(set => ({
  uploads: [],
  uploadBatch: null,

  allocId: () => {
    nextSeq += 1
    return `u${nextSeq}`
  },

  addUploads: jobs =>
    set(state => ({
      uploads: [...jobs, ...state.uploads],
    })),

  removeUpload: id => {
    singleUploadControllers.delete(id)
    set(state => ({
      uploads: state.uploads.filter(u => u.id !== id),
    }))
  },

  markUploadFailed: (id, error) => {
    singleUploadControllers.delete(id)
    set(state => ({
      uploads: state.uploads.map(u => (u.id === id ? { ...u, state: 'failed', error } : u)),
    }))
  },

  dismissUpload: id => {
    singleUploadControllers.delete(id)
    set(state => ({
      uploads: state.uploads.filter(u => u.id !== id),
    }))
  },

  registerUploadController: (id, controller) => {
    singleUploadControllers.set(id, controller)
  },

  unregisterUploadController: id => {
    singleUploadControllers.delete(id)
  },

  cancelUpload: id => {
    const controller = singleUploadControllers.get(id)
    singleUploadControllers.delete(id)
    controller?.abort()
    set(state => ({
      uploads: state.uploads.filter(u => u.id !== id),
    }))
  },

  beginBatchRun: () => {
    if (activeBatchController) {
      activeBatchController.abort()
    }
    activeBatchRunId += 1
    const controller = new AbortController()
    activeBatchController = controller
    return { runId: activeBatchRunId, controller }
  },

  isBatchRunCurrent: runId => runId === activeBatchRunId,

  finishBatchRun: runId => {
    if (runId === activeBatchRunId) {
      activeBatchController = null
    }
  },

  cancelActiveBatch: () => {
    const controller = activeBatchController
    activeBatchController = null
    if (controller) {
      controller.abort()
    }
    set(state => {
      if (!state.uploadBatch || !state.uploadBatch.active) return state
      return {
        uploadBatch: {
          ...state.uploadBatch,
          active: false,
          cancelled: true,
          phase: 'cancelled',
          currentName: '已取消剩余上传',
          finishedAt: Date.now(),
        },
      }
    })
  },

  setUploadBatch: batch => set({ uploadBatch: batch }),

  removeBatchFailedItem: id =>
    set(state => {
      if (!state.uploadBatch) return state
      const failedItems = state.uploadBatch.failedItems.filter(item => item.id !== id)
      return {
        uploadBatch: {
          ...state.uploadBatch,
          failed: failedItems.length,
          failedItems,
        },
      }
    }),

  dismissUploadBatch: () => set({ uploadBatch: null }),

  reset: () => {
    if (activeBatchController) {
      activeBatchController.abort()
      activeBatchController = null
    }
    for (const controller of singleUploadControllers.values()) {
      controller.abort()
    }
    singleUploadControllers.clear()
    nextSeq = 0
    activeBatchRunId = 0
    set({ uploads: [], uploadBatch: null })
  },
}))
