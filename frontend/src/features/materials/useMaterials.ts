import { useCallback, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  deleteMaterial,
  getMaterial,
  importMaterialFromUrl,
  listMaterialChapters,
  listMaterials,
  searchMaterials,
  uploadMaterial,
  uploadMaterialArchive,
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
import { formatUploadTitle, isIgnoredPath, type CollectedUploadFile } from './folderDrop'

/*
 * Server state for the materials library. The list is the whole shelf
 * (up to 500 items), fetched once; individual texts load on demand.
 */

export const MATERIAL_LIMIT = 500
// New materials are embedded in the background after upload; poll while any
// projection is still queued or indexing so the status settles on its own.
const INDEXING_POLL_MS = 4000

function hasIndexingMaterial(items: MaterialItem[] | undefined): boolean {
  return (items ?? []).some(m => m.retrieval_projection?.status === 'pending' || m.retrieval_projection?.status === 'indexing')
}

export interface UploadJob {
  id: string
  name: string
  state: 'uploading' | 'failed'
  error?: string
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
  const list = useQuery({
    queryKey: qk.materials,
    queryFn: () => listMaterials(MATERIAL_LIMIT),
    staleTime: 30_000,
    refetchInterval: query => (hasIndexingMaterial(query.state.data) ? INDEXING_POLL_MS : false),
  })
  const projects = useQuery({ queryKey: qk.projects, queryFn: listProjects, staleTime: 60_000 })
  const rag = useQuery({ queryKey: ['rag', 'health'], queryFn: getRagHealth, staleTime: 60_000, retry: false })
  const [uploads, setUploads] = useState<UploadJob[]>([])
  const seq = useRef(0)

  const patch = useCallback(
    (next: MaterialItem) => {
      qc.setQueryData<MaterialItem[]>(qk.materials, prev => (prev ?? []).map(m => (m.id === next.id ? { ...m, ...next, content: m.content } : m)))
    },
    [qc],
  )

  /** Upload files, folder entries, or .zip archives; returns the ids of landed materials. */
  const upload = useCallback(
    async (input: Array<File | CollectedUploadFile>, syncToRag = true): Promise<number[]> => {
      const entries: CollectedUploadFile[] = input
        .map(item => ('file' in item ? item : { file: item, relativePath: (item as File & { webkitRelativePath?: string }).webkitRelativePath || item.name }))
        .filter(item => !isIgnoredPath(item.relativePath || item.file.name))

      const archives: CollectedUploadFile[] = []
      const accepted: CollectedUploadFile[] = []
      const rejectedReasons: string[] = []

      for (const entry of entries) {
        if (isArchiveFile(entry.file)) {
          const check = checkArchiveUpload(entry.file)
          if (check.ok) archives.push(entry)
          else if (check.reason) rejectedReasons.push(check.reason)
          continue
        }
        const check = checkUpload(entry.file)
        if (check.ok) accepted.push(entry)
        else if (check.reason) rejectedReasons.push(check.reason)
      }

      if (rejectedReasons.length > 0) {
        if (rejectedReasons.length === 1) {
          toast.warning('这份文件没有上传', { description: rejectedReasons[0] })
        } else {
          toast.warning(`已跳过 ${rejectedReasons.length} 个不支持或无效文件`, {
            description: rejectedReasons.slice(0, 2).join('；'),
          })
        }
      }
      if (accepted.length === 0 && archives.length === 0) return []

      const allQueue = [
        ...archives.map(a => ({ kind: 'archive' as const, entry: a, id: `u${++seq.current}`, name: a.file.name })),
        ...accepted.map(a => ({ kind: 'file' as const, entry: a, id: `u${++seq.current}`, name: formatUploadTitle(a.file, a.relativePath) })),
      ]
      setUploads(prev => [...allQueue.map(q => ({ id: q.id, name: q.name, state: 'uploading' as const })), ...prev])

      const landed: number[] = []
      const batchMode = allQueue.length > 3
      let batchCreated = 0
      let batchDuplicates = 0

      const runQueue = async (concurrency: number) => {
        let cursor = 0
        const workers = Array.from({ length: Math.min(concurrency, allQueue.length) }, async () => {
          while (cursor < allQueue.length) {
            const item = allQueue[cursor++]
            try {
              if (item.kind === 'archive') {
                const res = await uploadMaterialArchive(item.entry.file, { syncToRag })
                setUploads(prev => prev.filter(u => u.id !== item.id))
                for (const m of res.uploaded) landed.push(m.id)
                const freshCount = res.uploaded.filter(m => !m.duplicate).length
                const dupCount = res.uploaded.length - freshCount
                const skipCount = res.skipped.length + res.failed.length
                if (res.uploaded.length === 0) {
                  toast.warning('压缩包里没有可导入的资料', {
                    description: skipCount > 0 ? `共跳过 ${skipCount} 个非支持或无效条目。` : '请确认包含 PDF、DOCX、MD 或 TXT 文件。',
                  })
                } else {
                  const parts = [`新增 ${freshCount} 份`]
                  if (dupCount > 0) parts.push(`复用已有 ${dupCount} 份`)
                  if (skipCount > 0) parts.push(`跳过 ${skipCount} 项`)
                  toast.success(`压缩包「${item.name}」导入完成`, { description: parts.join('，') })
                }
              } else {
                const title = formatUploadTitle(item.entry.file, item.entry.relativePath)
                const r = await uploadMaterial(item.entry.file, { title, syncToRag })
                landed.push(r.id)
                setUploads(prev => prev.filter(u => u.id !== item.id))
                if (batchMode) {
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
              const message = getApiErrorMessage(error, '上传失败，请稍后重试')
              setUploads(prev => prev.map(u => (u.id === item.id ? { ...u, state: 'failed', error: message } : u)))
            }
          }
        })
        await Promise.all(workers)
      }

      await runQueue(4)
      if (batchMode && (batchCreated > 0 || batchDuplicates > 0)) {
        const parts = []
        if (batchCreated > 0) parts.push(`新增 ${batchCreated} 份`)
        if (batchDuplicates > 0) parts.push(`复用已有 ${batchDuplicates} 份`)
        toast.success('批量导入完成', { description: parts.join('，') })
      }
      await qc.invalidateQueries({ queryKey: qk.materials })
      void qc.invalidateQueries({ queryKey: ['rag', 'health'] })
      return landed
    },
    [qc],
  )

  const dismissUpload = useCallback((id: string) => setUploads(prev => prev.filter(u => u.id !== id)), [])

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
      await qc.invalidateQueries({ queryKey: qk.materials })
      void qc.invalidateQueries({ queryKey: ['rag', 'health'] })
      return r.id
    },
    [qc],
  )

  return { list, projects, rag, uploads, upload, importUrl, dismissUpload, remove, retryIndex, setProjects, startLearning }
}
