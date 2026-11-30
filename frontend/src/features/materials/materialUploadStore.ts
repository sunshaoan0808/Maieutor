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
  kind: 'file' | 'archive'
  file: File
  relativePath: string
  baseFolder: string
  syncToRag: boolean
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
}

interface MaterialUploadState {
  uploads: UploadJob[]
  uploadBatch: UploadBatchProgress | null
  nextSeq: number
  allocId: () => string
  addUploads: (jobs: UploadJob[]) => void
  removeUpload: (id: string) => void
  markUploadFailed: (id: string, error: string) => void
  dismissUpload: (id: string) => void
  setUploadBatch: (batch: UploadBatchProgress | null) => void
  removeBatchFailedItem: (id: string) => void
  dismissUploadBatch: () => void
  reset: () => void
}

export const useMaterialUploadStore = create<MaterialUploadState>((set, get) => ({
  uploads: [],
  uploadBatch: null,
  nextSeq: 0,

  allocId: () => {
    const next = get().nextSeq + 1
    set({ nextSeq: next })
    return `u${next}`
  },

  addUploads: jobs =>
    set(state => ({
      uploads: [...jobs, ...state.uploads],
    })),

  removeUpload: id =>
    set(state => ({
      uploads: state.uploads.filter(u => u.id !== id),
    })),

  markUploadFailed: (id, error) =>
    set(state => ({
      uploads: state.uploads.map(u => (u.id === id ? { ...u, state: 'failed', error } : u)),
    })),

  dismissUpload: id =>
    set(state => ({
      uploads: state.uploads.filter(u => u.id !== id),
    })),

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

  reset: () => set({ uploads: [], uploadBatch: null, nextSeq: 0 }),
}))
