import { useCallback, useRef } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  deleteMaterial,
  getMaterial,
  importMaterialFromUrl,
  listMaterialChapters,
  listMaterials,
  searchMaterials,
  updateMaterial,
  uploadMaterial,
  uploadMaterialArchive,
  uploadMaterialAsset,
  type MaterialItem,
} from '../../services/materialApi'
import { batchUpdateProjectMaterials, listProjects } from '../../services/conversationApi'
import { retryRetrievalProjection } from '../../services/aiSettingsApi'
import { startLearningPipeline } from '../../services/learningApi'
import { getRagHealth } from '../../services/ragApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { toast } from '../../ui'
import { qk } from '../../app/queryClient'
import { checkArchiveUpload, checkUpload, displayTitle, isArchiveFile } from './materialModel'
import { buildMaterialTitle, formatUploadTitle, isIgnoredPath, parseMaterialPath, type CollectedUploadFile } from './folderDrop'
import {
  useMaterialUploadStore,
  type FailedUploadItem,
  type UploadBatchProgress,
  type UploadJob,
} from './materialUploadStore'

export type { FailedUploadItem, UploadBatchProgress, UploadJob }

/*
 * Server state for the materials library. The list is the whole shelf
 * (up to 500 items), fetched once; individual texts load on demand.
 */

export const MATERIAL_LIMIT = 500
// New materials are embedded in the background after upload; poll with
// exponential backoff while any projection is queued/indexing and stop once
// the ceiling is reached (manual refresh or new uploads restart polling).
export const INDEXING_POLL_DELAYS_MS = [4_000, 8_000, 15_000, 30_000] as const
export const INDEXING_POLL_MAX_ATTEMPTS = 12
export const INDEXING_POLL_MAX_DURATION_MS = 5 * 60_000

export interface IndexingPollState {
  attempts: number
  startedAt: number | null
  lastDataUpdatedAt: number
  lastDelay: number | false
}

export function createIndexingPollState(): IndexingPollState {
  return {
    attempts: 0,
    startedAt: null,
    lastDataUpdatedAt: -1,
    lastDelay: false,
  }
}

export function resetIndexingPoll(state: IndexingPollState): void {
  state.attempts = 0
  state.startedAt = null
  state.lastDataUpdatedAt = -1
  state.lastDelay = false
}

export function nextIndexingPollDelay(
  hasIndexing: boolean,
  dataUpdatedAt: number,
  state: IndexingPollState,
  now = Date.now(),
): number | false {
  if (!hasIndexing) {
    state.attempts = 0
    state.startedAt = null
    state.lastDataUpdatedAt = dataUpdatedAt
    state.lastDelay = false
    return false
  }
  if (state.startedAt !== null && dataUpdatedAt === state.lastDataUpdatedAt) {
    return state.lastDelay
  }
  if (state.startedAt === null) {
    state.startedAt = now
  }
  state.lastDataUpdatedAt = dataUpdatedAt
  if (state.attempts >= INDEXING_POLL_MAX_ATTEMPTS || now - state.startedAt >= INDEXING_POLL_MAX_DURATION_MS) {
    state.lastDelay = false
    return false
  }
  const delay = INDEXING_POLL_DELAYS_MS[Math.min(state.attempts, INDEXING_POLL_DELAYS_MS.length - 1)]
  state.attempts += 1
  state.lastDelay = delay
  return delay
}

function hasIndexingMaterial(items: MaterialItem[] | undefined): boolean {
  return (items ?? []).some(m => m.retrieval_projection?.status === 'pending' || m.retrieval_projection?.status === 'indexing')
}

const detailKey = (id: number) => ['materials', 'detail', id] as const
const chaptersKey = (id: number) => ['materials', id, 'chapters'] as const

export function useMaterialDetail(id: number | null) {
  const detail = useQuery({
    queryKey: detailKey(id ?? 0),
    queryFn: () => getMaterial(id!),
    enabled: id != null,
    staleTime: 5 * 60_000,
  })
  const chapters = useQuery({
    queryKey: chaptersKey(id ?? 0),
    queryFn: () => listMaterialChapters(id!),
    enabled: id != null,
    staleTime: 5 * 60_000,
  })
  return { detail, chapters }
}

export function useContentSearch(query: string, enabled: boolean) {
  const q = query.trim()
  return useQuery({
    queryKey: ['materials', 'search', q],
    queryFn: () => searchMaterials(q, { topK: 12 }),
    enabled: enabled && q.length >= 2,
    staleTime: 60_000,
    retry: false,
  })
}

export function useMaterialsLibrary() {
  const qc = useQueryClient()
  const pollStateRef = useRef<IndexingPollState>(createIndexingPollState())
  const list = useQuery({
    queryKey: qk.materials,
    queryFn: () => listMaterials(MATERIAL_LIMIT),
    staleTime: 30_000,
    refetchInterval: query =>
      nextIndexingPollDelay(hasIndexingMaterial(query.state.data), query.state.dataUpdatedAt, pollStateRef.current),
  })
  const projects = useQuery({ queryKey: qk.projects, queryFn: listProjects, staleTime: 60_000 })
  const rag = useQuery({ queryKey: ['rag', 'health'], queryFn: getRagHealth, staleTime: 60_000, retry: false })
  const uploads = useMaterialUploadStore(state => state.uploads)
  const uploadBatch = useMaterialUploadStore(state => state.uploadBatch)
  const dismissUpload = useMaterialUploadStore(state => state.dismissUpload)
  const dismissUploadBatch = useMaterialUploadStore(state => state.dismissUploadBatch)

  const refresh = useCallback(async () => {
    resetIndexingPoll(pollStateRef.current)
    await list.refetch()
  }, [list])

  const patch = useCallback(
    (next: MaterialItem) => {
      qc.setQueryData<MaterialItem[]>(qk.materials, prev => (prev ?? []).map(m => (m.id === next.id ? { ...m, ...next, content: m.content } : m)))
    },
    [qc],
  )

  /** Upload files, folder entries, or .zip archives; returns the ids of landed materials. */
  const upload = useCallback(
    async (input: Array<File | CollectedUploadFile>, syncToRag = true, baseFolder = ''): Promise<number[]> => {
      const store = useMaterialUploadStore.getState()
      const entries: CollectedUploadFile[] = input
        .map(item => ('file' in item ? item : { file: item, relativePath: (item as File & { webkitRelativePath?: string }).webkitRelativePath || item.name }))
        .filter(item => !isIgnoredPath(item.relativePath || item.file.name))

      const archives: CollectedUploadFile[] = []
      const accepted: CollectedUploadFile[] = []
      const companionImages: CollectedUploadFile[] = []
      const rejectedReasons: string[] = []
      const IMAGE_ASSET_RE = /\.(png|jpe?g|gif|webp|svg)$/i

      for (const entry of entries) {
        if (isArchiveFile(entry.file)) {
          const check = checkArchiveUpload(entry.file)
          if (check.ok) archives.push(entry)
          else if (check.reason) rejectedReasons.push(check.reason)
          continue
        }
        if (IMAGE_ASSET_RE.test(entry.file.name) && entry.file.size > 0 && entry.file.size <= 15 * 1024 * 1024) {
          companionImages.push(entry)
          continue
        }
        const check = checkUpload(entry.file)
        if (check.ok) accepted.push(entry)
        else if (check.reason) rejectedReasons.push(check.reason)
      }

      const allQueue = [
        ...archives.map(a => ({ kind: 'archive' as const, entry: a, id: store.allocId(), name: a.file.name })),
        ...accepted.map(a => ({ kind: 'file' as const, entry: a, id: store.allocId(), name: formatUploadTitle(a.file, a.relativePath, baseFolder) })),
      ]

      if (allQueue.length === 0) {
        if (rejectedReasons.length > 0) {
          useMaterialUploadStore.getState().setUploadBatch({
            active: false,
            total: rejectedReasons.length,
            done: rejectedReasons.length,
            created: 0,
            duplicates: 0,
            skipped: rejectedReasons.length,
            failed: 0,
            currentName: '仅支持文本、代码、PDF、Word、PPT、EPUB 或 ZIP 资料（图片等二进制文件已自动跳过）',
            failedItems: [],
          })
        }
        return []
      }

      const useProgressDock = allQueue.length > 1 || archives.length > 0 || rejectedReasons.length > 0
      if (!useProgressDock) {
        useMaterialUploadStore.getState().addUploads(
          allQueue.map(q => ({
            id: q.id,
            name: q.name,
            state: 'uploading' as const,
            kind: q.kind,
            file: q.entry.file,
            relativePath: q.entry.relativePath,
            baseFolder,
            syncToRag,
          })),
        )
      } else {
        useMaterialUploadStore.getState().setUploadBatch({
          active: true,
          total: allQueue.length,
          done: 0,
          created: 0,
          duplicates: 0,
          skipped: rejectedReasons.length,
          failed: 0,
          currentName: allQueue[0]?.name ?? '',
          failedItems: [],
        })
      }

      const landed: number[] = []
      const landedDocs: Array<{ id: number; dir: string }> = []
      const failedItems: FailedUploadItem[] = []
      let batchCreated = 0
      let batchDuplicates = 0
      let batchSkipped = rejectedReasons.length
      let batchFailed = 0
      let batchDone = 0

      const syncBatch = (active: boolean, currentName: string) => {
        if (!useProgressDock) return
        useMaterialUploadStore.getState().setUploadBatch({
          active,
          total: allQueue.length,
          done: batchDone,
          created: batchCreated,
          duplicates: batchDuplicates,
          skipped: batchSkipped,
          failed: batchFailed,
          currentName,
          failedItems: failedItems.slice(),
        })
      }

      const runQueue = async (concurrency: number) => {
        let cursor = 0
        const workers = Array.from({ length: Math.min(concurrency, allQueue.length) }, async () => {
          while (cursor < allQueue.length) {
            const item = allQueue[cursor++]
            syncBatch(true, item.name)
            try {
              if (item.kind === 'archive') {
                const res = await uploadMaterialArchive(item.entry.file, { syncToRag })
                useMaterialUploadStore.getState().removeUpload(item.id)
                for (const m of res.uploaded) landed.push(m.id)
                const freshCount = res.uploaded.filter(m => !m.duplicate).length
                const dupCount = res.uploaded.length - freshCount
                const skipCount = res.skipped.length + res.failed.length
                batchCreated += freshCount
                batchDuplicates += dupCount
                batchSkipped += skipCount
              } else {
                const title = formatUploadTitle(item.entry.file, item.entry.relativePath, baseFolder)
                const r = await uploadMaterial(item.entry.file, { title, syncToRag })
                landed.push(r.id)
                const rel = (item.entry.relativePath || item.entry.file.name).replace(/\\/g, '/')
                const slash = rel.lastIndexOf('/')
                const dir = slash >= 0 ? rel.slice(0, slash) : ''
                if (/\.(md|markdown|html|htm)$/i.test(item.entry.file.name)) {
                  landedDocs.push({ id: r.id, dir })
                }
                useMaterialUploadStore.getState().removeUpload(item.id)
                if (useProgressDock) {
                  if (r.duplicate) batchDuplicates += 1
                  else batchCreated += 1
                } else if (r.duplicate) {
                  toast.info('这份资料已经在资料库里', { description: `沿用已有的「${displayTitle(r.title)}」。` })
                } else if (r.content_status === 'failed') {
                  toast.warning('已上传，但没能读出文字', { description: `「${displayTitle(r.title)}」可能是扫描件。` })
                } else {
                  toast.success('已加入资料库', { description: displayTitle(r.title) })
                }
              }
            } catch (error) {
              batchFailed += 1
              const message = getApiErrorMessage(error, '上传失败，请稍后重试')
              if (!useProgressDock) {
                useMaterialUploadStore.getState().markUploadFailed(item.id, message)
              } else {
                failedItems.push({
                  id: item.id,
                  name: item.name,
                  error: message,
                  kind: item.kind,
                  file: item.entry.file,
                  relativePath: item.entry.relativePath,
                  baseFolder,
                  syncToRag,
                })
              }
            } finally {
              batchDone += 1
              syncBatch(true, item.name)
            }
          }
        })
        await Promise.all(workers)
      }

      await runQueue(4)
      if (companionImages.length > 0 && landedDocs.length > 0) {
        for (const img of companionImages) {
          const imgRel = (img.relativePath || img.file.name).replace(/\\/g, '/').replace(/^\/+/, '')
          const matched = landedDocs.filter(doc => !doc.dir || imgRel.startsWith(`${doc.dir}/`) || imgRel.split('/').length === 1)
          const targets = matched.length > 0 ? matched : landedDocs.length === 1 ? landedDocs : []
          for (const doc of targets) {
            const relFromDoc = doc.dir && imgRel.startsWith(`${doc.dir}/`) ? imgRel.slice(doc.dir.length + 1) : imgRel
            try {
              await uploadMaterialAsset(doc.id, img.file, relFromDoc)
            } catch {
              // Non-fatal: keep text material usable even if one image fails.
            }
          }
        }
      }
      syncBatch(false, '')
      resetIndexingPoll(pollStateRef.current)
      await qc.invalidateQueries({ queryKey: qk.materials })
      void qc.invalidateQueries({ queryKey: ['rag', 'health'] })
      return landed
    },
    [qc],
  )

  const retryUpload = useCallback(
    async (id: string): Promise<number[]> => {
      const state = useMaterialUploadStore.getState()
      const job = state.uploads.find(u => u.id === id)
      if (job?.file) {
        state.removeUpload(id)
        return upload(
          [{ file: job.file, relativePath: job.relativePath || job.file.name }],
          job.syncToRag ?? true,
          job.baseFolder ?? '',
        )
      }
      const batchItem = state.uploadBatch?.failedItems.find(item => item.id === id)
      if (batchItem) {
        state.removeBatchFailedItem(id)
        return upload(
          [{ file: batchItem.file, relativePath: batchItem.relativePath || batchItem.file.name }],
          batchItem.syncToRag,
          batchItem.baseFolder,
        )
      }
      return []
    },
    [upload],
  )

  const retryFailedBatch = useCallback(async (): Promise<number[]> => {
    const batch = useMaterialUploadStore.getState().uploadBatch
    if (!batch || batch.active || batch.failedItems.length === 0) return []
    const items = batch.failedItems.slice()
    useMaterialUploadStore.getState().dismissUploadBatch()
    const first = items[0]
    return upload(
      items.map(item => ({ file: item.file, relativePath: item.relativePath || item.file.name })),
      first.syncToRag,
      first.baseFolder,
    )
  }, [upload])

  const remove = useCallback(
    async (m: MaterialItem) => {
      await deleteMaterial(m.id)
      qc.setQueryData<MaterialItem[]>(qk.materials, prev => (prev ?? []).filter(x => x.id !== m.id))
      qc.removeQueries({ queryKey: detailKey(m.id) })
      // Deleting a material also removes its goals, chapters and tasks.
      void qc.invalidateQueries({ queryKey: ['goals'] })
      void qc.invalidateQueries({ queryKey: qk.dashboard })
      void qc.invalidateQueries({ queryKey: ['rag', 'health'] })
    },
    [qc],
  )

  const retryIndex = useCallback(
    async (m: MaterialItem) => {
      try {
        resetIndexingPoll(pollStateRef.current)
        const projection = await retryRetrievalProjection(m.id)
        patch({ ...m, retrieval_projection: projection })
        if (projection.status === 'ready') toast.success('语义索引已建好')
        else toast.warning('还是只能按关键词检索', { description: projection.last_error || '向量模型可能还没配置。' })
      } catch (error) {
        toast.error(getApiErrorMessage(error, '重建索引失败'))
      }
    },
    [patch],
  )

  const setProjects = useCallback(
    async (m: MaterialItem, next: number[]) => {
      const current = new Set(m.project_ids ?? [])
      const wanted = new Set(next)
      const add = [...wanted].filter(id => !current.has(id))
      const drop = [...current].filter(id => !wanted.has(id))
      await Promise.all([
        ...add.map(pid => batchUpdateProjectMaterials(pid, [m.id], [])),
        ...drop.map(pid => batchUpdateProjectMaterials(pid, [], [m.id])),
      ])
      patch({ ...m, project_ids: [...wanted].sort((a, b) => a - b) })
      void qc.invalidateQueries({ queryKey: qk.projects })
    },
    [patch, qc],
  )

  const startLearning = useCallback(
    async (m: MaterialItem) => {
      const r = await startLearningPipeline(m.id)
      // Chapter metadata changes after analysis. Only confirmation changes
      // goals/tasks; PlanProposalSheet invalidates those after explicit accept.
      void qc.invalidateQueries({ queryKey: chaptersKey(m.id) })
      void qc.invalidateQueries({ queryKey: ['review'] })
      return r
    },
    [qc],
  )

  const importUrl = useCallback(
    async (url: string, title?: string, syncToRag = true): Promise<number | null> => {
      const r = await importMaterialFromUrl(url, { title, syncToRag })
      if (r.duplicate) {
        toast.info('这篇网页资料已经在资料库里', { description: `沿用已有的「${displayTitle(r.title)}」。` })
      } else {
        toast.success('已剪藏网页到资料库', { description: displayTitle(r.title) })
      }
      resetIndexingPoll(pollStateRef.current)
      await qc.invalidateQueries({ queryKey: qk.materials })
      void qc.invalidateQueries({ queryKey: ['rag', 'health'] })
      return r.id
    },
    [qc],
  )

  const moveToFolder = useCallback(
    async (material: MaterialItem, targetFolder: string) => {
      const parsed = parseMaterialPath(material.title)
      const nextTitle = buildMaterialTitle(targetFolder, parsed.name)
      if (nextTitle === material.title) return
      const updated = await updateMaterial(material.id, { title: nextTitle })
      patch(updated)
      void qc.invalidateQueries({ queryKey: qk.materials })
      toast.success(targetFolder ? `已移动到「${targetFolder}」` : '已移回资料库根目录')
    },
    [patch, qc],
  )

  const moveManyToFolder = useCallback(
    async (materials: MaterialItem[], targetFolder: string) => {
      let moved = 0
      for (const material of materials) {
        const parsed = parseMaterialPath(material.title)
        const nextTitle = buildMaterialTitle(targetFolder, parsed.name)
        if (nextTitle === material.title) continue
        const updated = await updateMaterial(material.id, { title: nextTitle })
        patch(updated)
        moved += 1
      }
      if (moved > 0) {
        await qc.invalidateQueries({ queryKey: qk.materials })
        toast.success(targetFolder ? `已移动 ${moved} 份资料到「${targetFolder}」` : `已将 ${moved} 份资料移回根目录`)
      }
    },
    [patch, qc],
  )

  const removeMany = useCallback(
    async (ids: number[]) => {
      const deleted = new Set<number>()
      let failed = 0
      for (const id of ids) {
        try {
          await deleteMaterial(id)
          deleted.add(id)
          qc.removeQueries({ queryKey: detailKey(id) })
          qc.removeQueries({ queryKey: chaptersKey(id) })
        } catch {
          failed += 1
        }
      }
      if (deleted.size > 0) {
        qc.setQueryData<MaterialItem[]>(qk.materials, prev => (prev ?? []).filter(x => !deleted.has(x.id)))
        void qc.invalidateQueries({ queryKey: qk.projects })
        void qc.invalidateQueries({ queryKey: qk.dashboard })
        void qc.invalidateQueries({ queryKey: ['rag', 'health'] })
      }
      if (failed > 0) {
        toast.warning(`已删除 ${deleted.size} 份资料，${failed} 份删除失败`)
      } else if (deleted.size > 0) {
        toast.success(`已删除 ${deleted.size} 份资料`)
      }
    },
    [qc],
  )

  return {
    list,
    projects,
    rag,
    uploads,
    uploadBatch,
    dismissUploadBatch,
    upload,
    retryUpload,
    retryFailedBatch,
    refresh,
    importUrl,
    dismissUpload,
    remove,
    removeMany,
    retryIndex,
    setProjects,
    startLearning,
    moveToFolder,
    moveManyToFolder,
  }
}
