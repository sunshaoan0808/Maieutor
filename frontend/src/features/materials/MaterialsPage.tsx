import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { qk } from '../../app/queryClient'
import { ArrowUpDown, BookOpen, Check, CheckCircle2, ChevronRight, ChevronsDownUp, ChevronsUpDown, CircleAlert, FilePlus2, FileSearch, FileUp, Folder, FolderInput, FolderPlus, FolderUp, GitBranch, Library, Link2, ListChecks, Loader2, MessageSquareText, MoreHorizontal, Pencil, Plus, RefreshCw, Search, SquarePen, TextSearch, Trash2, Upload, X } from 'lucide-react'
import { tr, trf } from '../../i18n'
import { useAuthStore } from '../../stores/authStore'
import { Button, IconButton, Skeleton } from '../../ui/controls'
import { Field, Input } from '../../ui/forms'
import { Empty, Notice } from '../../ui/layout'
import { Confirm, Dialog, Menu, type MenuEntry } from '../../ui/overlays'
import { toast } from '../../ui/toast'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  autoFileMaterials,
  undoAutoFileMaterials,
  type AutoFileBatchResponse,
  type AutoFileMovedItem,
  type MaterialItem,
  type MaterialSortMode,
  type MaterialSortPreferences,
} from '../../services/materialApi'
import { usePageChrome } from '../../app/shell/shellStore'
import { shortDate } from '../../lib/dates'
import { isNativeShell, onNative, postNative } from '../../lib/nativeBridge'
import {
  ACCEPT_UPLOAD_ATTR,
  KIND_META,
  displayTitle,
  filterMaterials,
  kindOf,
  readinessOf,
  snippetAround,
  sortMaterials,
  splitHighlight,
} from './materialModel'
import { ExtractionReportDialog } from './ExtractionReportDialog'
import { PaperSearchDialog } from './PaperSearchDialog'
import {
  FOLDER_SEP,
  buildMaterialTree,
  extractDroppedFilesWithMeta,
  normalizeFolderPath,
  parseMaterialPath,
  resolveFolderSortMode,
  type CollectedUploadFile,
  type MaterialTreeNode,
} from './folderDrop'
import { MATERIAL_LIMIT, useContentSearch, useMaterialsLibrary, type UploadJob } from './useMaterials'
import { MAIEUTOR_MATERIAL_DRAG_MIME } from './NoteTreeSection'
import { AutoFilingBar } from './AutoFilingBar'
import { DistillationUpgradeBanner } from './DistillationProgressBar'
import { useMaterialUploadStore } from './materialUploadStore'
import s from './materials.module.css'

// The shelf is the heavy route's landing surface: keep the reader, markdown
// stack, EPUB/PDF viewers and bulk tools out of the list's first-load graph.
const MaterialReader = lazy(() => import('./MaterialReader').then(m => ({ default: m.MaterialReader })))
const FolderMindmapView = lazy(() => import('./FolderMindmapView').then(m => ({ default: m.FolderMindmapView })))
const MaterialBulkTools = lazy(() => import('./MaterialBulkTools').then(m => ({ default: m.MaterialBulkTools })))

type ProjectFilter = 'all' | 'none' | number

type MaterialSortGroup = 'name' | 'updated' | 'created'

const MATERIAL_SORT_OPTIONS: ReadonlyArray<{
  value: MaterialSortMode
  group: MaterialSortGroup
  label: string
  shortLabel: string
  badge: string
}> = [
  { value: 'name_asc', group: 'name', label: '文件名（数字 / A→Z）', shortLabel: 'A→Z', badge: 'A→Z' },
  { value: 'name_desc', group: 'name', label: '文件名（Z→A）', shortLabel: 'Z→A', badge: 'Z→A' },
  { value: 'updated_desc', group: 'updated', label: '编辑时间（从新到旧）', shortLabel: '编辑↓', badge: '编辑↓' },
  { value: 'updated_asc', group: 'updated', label: '编辑时间（从旧到新）', shortLabel: '编辑↑', badge: '编辑↑' },
  { value: 'created_desc', group: 'created', label: '创建时间（从新到旧）', shortLabel: '创建↓', badge: '创建↓' },
  { value: 'created_asc', group: 'created', label: '创建时间（从旧到新）', shortLabel: '创建↑', badge: '创建↑' },
]

function getMaterialSortOption(mode: MaterialSortMode) {
  return MATERIAL_SORT_OPTIONS.find(opt => opt.value === mode) ?? MATERIAL_SORT_OPTIONS[0]
}

function buildGroupedSortMenuEntries(
  keyPrefix: string,
  activeMode: MaterialSortMode | null,
  onSelectMode: (mode: MaterialSortMode) => void,
): MenuEntry[] {
  const entries: MenuEntry[] = []
  let sepCount = 0
  let prevGroup: MaterialSortGroup | null = null

  for (const opt of MATERIAL_SORT_OPTIONS) {
    if (prevGroup !== null && prevGroup !== opt.group) {
      sepCount += 1
      entries.push({ key: `sort-sep-${sepCount}`, type: 'separator' })
    }
    prevGroup = opt.group
    entries.push({
      key: `${keyPrefix}-${opt.value}`,
      label: opt.label,
      icon:
        activeMode === opt.value ? (
          <Check strokeWidth={1.75} className={s.sortCheckIcon} />
        ) : (
          <span className={s.sortCheckSpacer} aria-hidden />
        ),
      onSelect: () => {
        if (activeMode !== opt.value) onSelectMode(opt.value)
      },
    })
  }

  return entries
}

export function MaterialsPage() {
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const qc = useQueryClient()
  const lib = useMaterialsLibrary({ subscribeUploadBatch: false })
  const defaultSort = lib.sortPreferences.default_sort
  const defaultSortOption = getMaterialSortOption(defaultSort)
  const nativeShell = isNativeShell()
  const refreshList = lib.refresh

  // 原生壳内「导入 PDF」的结果回传：成功即提示并刷新资料库
  useEffect(() => {
    return onNative(msg => {
      if (msg.type !== 'pdfImport') return
      const data = msg.data as { ok?: boolean; message?: string } | undefined
      const message = data?.message ?? ''
      if (data?.ok) {
        toast.success(message || '已导入 PDF')
        void refreshList()
      } else if (message) {
        toast.error(message)
      }
    })
  }, [refreshList])
  const [query, setQuery] = useState('')
  const [mode, setMode] = useState<'title' | 'content'>('title')
  const [project, setProject] = useState<ProjectFilter>('all')
  const [bulkMode, setBulkMode] = useState(false)
  const [bulkSelected, setBulkSelected] = useState<number[]>([])
  const [dragging, setDragging] = useState(false)
  const [urlDialogOpen, setUrlDialogOpen] = useState(false)
  const [urlInput, setUrlInput] = useState('')
  const [urlTitle, setUrlTitle] = useState('')
  const [paperSearchOpen, setPaperSearchOpen] = useState(false)
  const userId = useAuthStore(st => st.user?.id)
  const customFolderKey = `mx.materials.folders.${userId ?? 'anon'}`
  const [expandedFolders, setExpandedFolders] = useState<Set<string>>(() => new Set())
  const [customFolders, setCustomFolders] = useState<string[]>(() => {
    try {
      const raw = window.localStorage.getItem(`mx.materials.folders.${useAuthStore.getState().user?.id ?? 'anon'}`)
      const parsed = raw ? JSON.parse(raw) : []
      return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === 'string') : []
    } catch {
      return []
    }
  })
  const [newFolderOpen, setNewFolderOpen] = useState(false)
  const [newFolderParent, setNewFolderParent] = useState('')
  const [newFolderName, setNewFolderName] = useState('')
  const [movingMaterials, setMovingMaterials] = useState<MaterialItem[] | null>(null)
  const [deletingMaterial, setDeletingMaterial] = useState<MaterialItem | null>(null)
  const [renamingMaterial, setRenamingMaterial] = useState<MaterialItem | null>(null)
  const [renameMaterialName, setRenameMaterialName] = useState('')
  const [renamingFolder, setRenamingFolder] = useState<string | null>(null)
  const [renameFolderName, setRenameFolderName] = useState('')
  const [movingFolder, setMovingFolder] = useState<string | null>(null)
  const [moveFolderCustom, setMoveFolderCustom] = useState('')
  const [deletingFolder, setDeletingFolder] = useState<MaterialTreeNode<MaterialItem> | null>(null)
  const [pendingEditId, setPendingEditId] = useState<number | null>(null)
  const [moveCustomFolder, setMoveCustomFolder] = useState('')
  const [draggingMaterialId, setDraggingMaterialId] = useState<number | null>(null)
  const [dropFolderPath, setDropFolderPath] = useState<string | null>(null)
  const [autoFilingCount, setAutoFilingCount] = useState(0)
  const [autoFilingBatch, setAutoFilingBatch] = useState<AutoFileBatchResponse | null>(null)
  const [autoFilingUndoing, setAutoFilingUndoing] = useState<string | null>(null)
  const [autoFiledFolders, setAutoFiledFolders] = useState<Set<string>>(() => new Set())
  const autoFiledPulseTimerRef = useRef<number | null>(null)
  const [urlImporting, setUrlImporting] = useState(false)
  const [qcReportOpen, setQcReportOpen] = useState<{ id: number; title: string } | null>(null)

  const saveCustomFolders = (next: string[]) => {
    const unique = Array.from(new Set(next.map(normalizeFolderPath).filter(Boolean)))
    setCustomFolders(unique)
    try {
      window.localStorage.setItem(customFolderKey, JSON.stringify(unique))
    } catch {
      // Ignore storage errors.
    }
  }
  const fileRef = useRef<HTMLInputElement | null>(null)
  const folderRef = useRef<HTMLInputElement | null>(null)
  const dragDepth = useRef(0)
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    for (const el of [folderRef.current]) {
      if (!el) continue
      el.setAttribute('webkitdirectory', '')
      el.setAttribute('directory', '')
    }
  }, [])

  const items = lib.list.data ?? []
  const semantic = Boolean(lib.rag.data?.embedding_enabled || lib.rag.data?.rag_online)
  const projects = lib.projects.data ?? []
  const selectedId = Number(params.get('id')) || null
  const selected = items.find(m => m.id === selectedId) ?? null
  const activeFolderMindmap = params.get('folder_mindmap') || null

  const openFolderMindmap = (folderPath: string) => {
    const next = new URLSearchParams(params)
    next.set('folder_mindmap', folderPath)
    setParams(next)
  }

  const closeFolderMindmap = () => {
    const next = new URLSearchParams(params)
    next.delete('folder_mindmap')
    setParams(next, { replace: true })
  }

  const select = (id: number | null) => {
    const next = new URLSearchParams(params)
    next.delete('folder_mindmap')
    if (id !== selectedId) {
      // Chapter and task belong to the previous material's learning entry.
      next.delete('chapter')
      next.delete('task')
    }
    if (id == null) next.delete('id')
    else next.set('id', String(id))
    setParams(next, { replace: id != null && selectedId != null })
  }

  // Desktop: open the newest material by default so the reader is never blank,
  // but wait for the shelf to paint and the tab to go idle first. Otherwise the
  // reader's fonts/images compete with the list on first entry.
  useEffect(() => {
    if (activeFolderMindmap || selectedId != null || items.length === 0) return
    if (!window.matchMedia('(min-width: 821px)').matches) return
    let cancelled = false
    let idleHandle: number | undefined
    let timer: number | undefined
    const openNewest = () => {
      if (cancelled) return
      const next = new URLSearchParams(params)
      const first = sortMaterials(items, defaultSort)[0]
      if (first) {
        next.set('id', String(first.id))
        setParams(next, { replace: true })
      }
    }
    if (typeof window.requestIdleCallback === 'function') {
      idleHandle = window.requestIdleCallback(openNewest, { timeout: 1500 })
    } else {
      timer = window.setTimeout(openNewest, 600)
    }
    return () => {
      cancelled = true
      if (idleHandle !== undefined) window.cancelIdleCallback(idleHandle)
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [items, selectedId, activeFolderMindmap, params, setParams])

  // /materials?upload=1 (from 今天 / onboarding) opens the file picker.
  useEffect(() => {
    if (params.get('upload') !== '1') return
    const next = new URLSearchParams(params)
    next.delete('upload')
    setParams(next, { replace: true })
    requestAnimationFrame(() => fileRef.current?.click())
  }, [])

  const shown = useMemo(
    () => sortMaterials(filterMaterials(items, { query: mode === 'title' ? query : '', kind: 'all', projectId: project }), defaultSort),
    [items, query, mode, project, defaultSort],
  )
  const search = useContentSearch(query, mode === 'content')
  const toggleBulkSelected = (id: number, checked: boolean) => {
    setBulkSelected(current => {
      if (!checked) return current.filter(value => value !== id)
      if (current.includes(id)) return current
      return [...current, id]
    })
  }

  usePageChrome({
    title: '资料库',
    bare: true,
  })

  const pulseAutoFiledFolders = useCallback((folders: string[]) => {
    const unique = Array.from(new Set(folders.map(f => normalizeFolderPath(f)).filter(Boolean)))
    if (unique.length === 0) return
    const toExpand = new Set<string>()
    for (const folder of unique) {
      const parts = folder.split(FOLDER_SEP).filter(Boolean)
      for (let i = 1; i <= parts.length; i += 1) {
        toExpand.add(parts.slice(0, i).join(FOLDER_SEP))
      }
    }
    setExpandedFolders(prev => {
      const next = new Set(prev)
      toExpand.forEach(p => next.add(p))
      return next
    })
    setAutoFiledFolders(new Set(unique))
    if (autoFiledPulseTimerRef.current != null) {
      window.clearTimeout(autoFiledPulseTimerRef.current)
    }
    autoFiledPulseTimerRef.current = window.setTimeout(() => {
      setAutoFiledFolders(new Set())
      autoFiledPulseTimerRef.current = null
    }, 1700)
  }, [])

  useEffect(() => () => {
    if (autoFiledPulseTimerRef.current != null) {
      window.clearTimeout(autoFiledPulseTimerRef.current)
    }
  }, [])

  const triggerAutoFiling = useCallback(async (materialIds: number[]) => {
    const cleanIds = Array.from(new Set(materialIds.filter(id => Number.isFinite(id) && id > 0)))
    if (cleanIds.length === 0 || typeof autoFileMaterials !== 'function') return
    setAutoFilingCount(c => c + cleanIds.length)
    try {
      const res = await autoFileMaterials(cleanIds)
      if (!mountedRef.current) return
      if (res && res.status === 'applied' && res.moved.length > 0) {
        setAutoFilingBatch(res)
        await qc.invalidateQueries({ queryKey: qk.materials })
        void qc.invalidateQueries({ queryKey: qk.projects })
        pulseAutoFiledFolders(res.moved.map(item => item.target_folder))
      }
    } catch {
      // Silent degradation: never interrupt or alarm after a successful import.
    } finally {
      if (mountedRef.current) {
        setAutoFilingCount(c => Math.max(0, c - cleanIds.length))
      }
    }
  }, [pulseAutoFiledFolders, qc])

  const handleLocateAutoFiled = useCallback((item: AutoFileMovedItem) => {
    pulseAutoFiledFolders([item.target_folder])
    select(item.material_id)
  }, [pulseAutoFiledFolders])

  const handleReassignAutoFiled = useCallback((item: AutoFileMovedItem) => {
    const target = items.find(m => m.id === item.material_id)
    if (!target) {
      toast.info(tr('请稍候，资料列表同步中…'))
      return
    }
    setMovingMaterials([target])
    setMoveCustomFolder('')
  }, [items])

  const handleUndoAutoFilingAll = useCallback(async () => {
    if (!autoFilingBatch?.batch_id || autoFilingUndoing) return
    setAutoFilingUndoing('all')
    try {
      const res = await undoAutoFileMaterials(autoFilingBatch.batch_id)
      if (!mountedRef.current) return
      setAutoFilingBatch(null)
      await qc.invalidateQueries({ queryKey: qk.materials })
      void qc.invalidateQueries({ queryKey: qk.projects })
      if (res.restored_ids.length > 0) {
        toast.success(tr('已撤回本次自动整理，恢复到原位置'))
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error, tr('撤回自动整理失败，请稍后重试')))
    } finally {
      if (mountedRef.current) setAutoFilingUndoing(null)
    }
  }, [autoFilingBatch, autoFilingUndoing, qc])

  const handleUndoAutoFilingItem = useCallback(async (item: AutoFileMovedItem) => {
    if (!autoFilingBatch?.batch_id || autoFilingUndoing) return
    setAutoFilingUndoing(String(item.material_id))
    try {
      const res = await undoAutoFileMaterials(autoFilingBatch.batch_id, item.material_id)
      if (!mountedRef.current) return
      setAutoFilingBatch(prev => {
        if (!prev) return null
        const nextMoved = prev.moved.map(m =>
          m.material_id === item.material_id ? { ...m, reverted: true } : m,
        )
        return nextMoved.some(m => !m.reverted) ? { ...prev, moved: nextMoved } : null
      })
      await qc.invalidateQueries({ queryKey: qk.materials })
      void qc.invalidateQueries({ queryKey: qk.projects })
      if (res.restored_ids.length > 0) {
        toast.success(trf('已将「{0}」退回原位置', [item.leaf_title]))
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error, tr('撤回失败，请稍后重试')))
    } finally {
      if (mountedRef.current) setAutoFilingUndoing(null)
    }
  }, [autoFilingBatch, autoFilingUndoing, qc])

  const submitUrlImport = async () => {
    const clean = urlInput.trim()
    if (!clean || urlImporting) return
    setUrlImporting(true)
    try {
      const id = await lib.importUrl(clean, urlTitle.trim() || undefined)
      if (!mountedRef.current) return
      setUrlDialogOpen(false)
      setUrlInput('')
      setUrlTitle('')
      if (id) {
        select(id)
        void triggerAutoFiling([id])
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error, '网页导入失败，请检查地址是否为可公开访问的 HTTP/HTTPS 网页'))
    } finally {
      if (mountedRef.current) setUrlImporting(false)
    }
  }

  const handleFiles = async (
    files: FileList | Array<File | CollectedUploadFile> | null,
    options?: { truncatedCount?: number },
  ) => {
    if (!files || files.length === 0) return
    const landed = await lib.upload(Array.from(files), true, '', options)
    if (mountedRef.current && landed.length > 0) select(landed[0])
  }

  const handleRetryUpload = async (id: string) => {
    const landed = await lib.retryUpload(id)
    if (mountedRef.current && landed.length > 0) select(landed[0])
  }

  const handleRetryFailedBatch = async () => {
    const landed = await lib.retryFailedBatch()
    if (mountedRef.current && landed.length > 0) select(landed[0])
  }

  const toggleFolder = (path: string) => {
    setExpandedFolders(prev => {
      const next = new Set(prev)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
  }

  const expandFolderAncestors = (path: string) => {
    const segs = normalizeFolderPath(path).split(FOLDER_SEP).filter(Boolean)
    if (segs.length === 0) return
    setExpandedFolders(prev => {
      const next = new Set(prev)
      for (let i = 1; i <= segs.length; i++) {
        next.add(segs.slice(0, i).join(FOLDER_SEP))
      }
      return next
    })
  }

  const openNewFolderDialog = (parentPath = '') => {
    setNewFolderParent(normalizeFolderPath(parentPath))
    setNewFolderName('')
    setNewFolderOpen(true)
  }

  const createFolder = () => {
    const cleanInput = normalizeFolderPath(newFolderName)
    if (!cleanInput) return
    const fullPath = normalizeFolderPath(newFolderParent ? `${newFolderParent}/${cleanInput}` : cleanInput)
    if (!fullPath) return
    saveCustomFolders([...customFolders, fullPath])
    expandFolderAncestors(fullPath)
    setNewFolderParent('')
    setNewFolderName('')
    setNewFolderOpen(false)
    toast.success(`已新建文件夹「${fullPath}」`)
  }

  const handleCreateMarkdown = async (folderPath = '') => {
    const targetFolder = normalizeFolderPath(folderPath)
    try {
      const created = await lib.createMarkdownDoc(targetFolder)
      if (!mountedRef.current) return
      if (targetFolder) expandFolderAncestors(targetFolder)
      setPendingEditId(created.id)
      select(created.id)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '新建 Markdown 文档失败'))
    }
  }

  const removeCustomFolder = (path: string) => {
    saveCustomFolders(customFolders.filter(f => f !== path && !f.startsWith(`${path}${FOLDER_SEP}`)))
    setExpandedFolders(prev => {
      const next = new Set(prev)
      for (const item of next) {
        if (item === path || item.startsWith(`${path}${FOLDER_SEP}`)) next.delete(item)
      }
      return next
    })
    void lib.remapSortPreferences(path, null)
  }

  const remapFolderPaths = (oldPath: string, nextPath: string) => {
    const remap = (value: string): string => {
      if (value === oldPath) return nextPath
      if (value.startsWith(`${oldPath}${FOLDER_SEP}`)) {
        const suffix = value.slice(oldPath.length + FOLDER_SEP.length)
        return nextPath ? `${nextPath}${FOLDER_SEP}${suffix}` : suffix
      }
      return value
    }
    saveCustomFolders(customFolders.map(remap).filter(Boolean))
    setExpandedFolders(prev => {
      const next = new Set<string>()
      for (const item of prev) {
        const mapped = remap(item)
        if (mapped) next.add(mapped)
      }
      if (nextPath) {
        const segs = nextPath.split(FOLDER_SEP).filter(Boolean)
        for (let i = 1; i <= segs.length; i++) {
          next.add(segs.slice(0, i).join(FOLDER_SEP))
        }
      }
      return next
    })
  }

  const submitRenameMaterial = async () => {
    if (!renamingMaterial) return
    const trimmed = renameMaterialName.trim()
    if (!trimmed) return
    const parsed = parseMaterialPath(renamingMaterial.title)
    const nextLeaf =
      parsed.name.toLowerCase().endsWith('.md') && !trimmed.toLowerCase().endsWith('.md')
        ? `${trimmed}.md`
        : trimmed
    try {
      await lib.renameMaterial(renamingMaterial, nextLeaf)
      setRenamingMaterial(null)
      setRenameMaterialName('')
      toast.success('已重命名')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '重命名失败'))
    }
  }

  const submitRenameFolder = async () => {
    if (!renamingFolder) return
    const cleanLeaf = normalizeFolderPath(renameFolderName)
    if (!cleanLeaf) return
    const segments = renamingFolder.split(FOLDER_SEP).filter(Boolean)
    const parent = segments.slice(0, -1).join(FOLDER_SEP)
    const nextPath = parent ? `${parent}${FOLDER_SEP}${cleanLeaf}` : cleanLeaf
    if (nextPath === renamingFolder) {
      setRenamingFolder(null)
      setRenameFolderName('')
      return
    }
    try {
      await lib.renameOrMoveFolder(renamingFolder, nextPath)
      remapFolderPaths(renamingFolder, nextPath)
      setRenamingFolder(null)
      setRenameFolderName('')
      toast.success(`已重命名为「${nextPath}」`)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '重命名文件夹失败'))
    }
  }

  const submitMoveFolder = async (targetParent: string) => {
    if (!movingFolder) return
    const leafName = movingFolder.split(FOLDER_SEP).filter(Boolean).pop() ?? movingFolder
    const cleanParent = normalizeFolderPath(targetParent)
    const nextPath = cleanParent ? `${cleanParent}${FOLDER_SEP}${leafName}` : leafName
    if (nextPath === movingFolder) {
      setMovingFolder(null)
      setMoveFolderCustom('')
      return
    }
    try {
      await lib.renameOrMoveFolder(movingFolder, nextPath)
      remapFolderPaths(movingFolder, nextPath)
      setMovingFolder(null)
      setMoveFolderCustom('')
      toast.success(cleanParent ? `已移动到「${cleanParent}」` : '已移至根目录')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '移动文件夹失败'))
    }
  }

  const requestDeleteFolder = (node: MaterialTreeNode<MaterialItem>) => {
    if (node.totalCount === 0) {
      removeCustomFolder(node.path)
      toast.success(`已删除空文件夹「${node.name}」`)
      return
    }
    setDeletingFolder(node)
  }

  const handleDropMaterialToFolder = async (materialId: number, targetFolder: string) => {
    const item = items.find(m => m.id === materialId)
    if (!item) return
    try {
      await lib.moveToFolder(item, targetFolder)
      if (targetFolder) expandFolderAncestors(targetFolder)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '移动资料失败'))
    }
  }

  const onDragEnter = (e: DragEvent) => {
    if (!e.dataTransfer.types.includes('Files')) return
    e.preventDefault()
    dragDepth.current += 1
    setDragging(true)
  }
  const onDragLeave = () => {
    dragDepth.current = Math.max(0, dragDepth.current - 1)
    if (dragDepth.current === 0) setDragging(false)
  }
  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    dragDepth.current = 0
    setDragging(false)
    void extractDroppedFilesWithMeta(e.dataTransfer).then(({ files, truncatedCount }) =>
      handleFiles(files, { truncatedCount }),
    )
  }

  const filtered = query.trim().length > 0 || project !== 'all'
  const folderTree = useMemo(
    () => buildMaterialTree(shown, customFolders, lib.sortPreferences),
    [shown, customFolders, lib.sortPreferences],
  )
  const useHierarchy = mode === 'title' && !filtered
  const visibleFiles = shown
  const activeProjects = projects.filter(p => !p.is_archived)
  const allExpanded =
    folderTree.allFolders.length > 0 && folderTree.allFolders.every(p => expandedFolders.has(p))
  const toggleExpandAll = () => {
    setExpandedFolders(allExpanded ? new Set() : new Set(folderTree.allFolders))
  }

  return (
    <div
      className={s.root}
      data-open={(selected || activeFolderMindmap) ? true : undefined}
      onDragEnter={onDragEnter}
      onDragOver={e => e.dataTransfer.types.includes('Files') && e.preventDefault()}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
    >
      <input
        ref={fileRef}
        type="file"
        multiple
        accept={ACCEPT_UPLOAD_ATTR}
        hidden
        onChange={e => {
          void handleFiles(e.target.files)
          e.target.value = ''
        }}
      />
      <input
        ref={folderRef}
        type="file"
        multiple
        hidden
        onChange={e => {
          void handleFiles(e.target.files)
          e.target.value = ''
        }}
      />
      <aside
        className={s.shelf}
        aria-label="资料列表"
        style={{ position: 'relative' }}
      >
        <div className={s.shelfHead}>
          <div className={s.shelfTitleRow}>
            <h1 className={s.shelfTitle}>资料库</h1>
            <span className={s.shelfCount}>{items.length}</span>
            <span className={s.shelfTitleEnd}>
              <DistillationUpgradeBanner variant="header-pill" />
              <IconButton label={mode === 'title' ? '改为搜正文' : '改为搜标题'} size="sm" active={mode === 'content'} onClick={() => setMode(m => (m === 'title' ? 'content' : 'title'))}>
                {mode === 'content' ? <TextSearch /> : <FileSearch />}
              </IconButton>
            </span>
          </div>
          <Input
            size="sm"
            prefix={<Search />}
            placeholder={mode === 'content' ? '在所有资料的正文里搜索' : '按标题筛选'}
            aria-label={mode === 'content' ? '搜索资料正文' : '按标题筛选资料'}
            value={query}
            onChange={e => setQuery(e.target.value)}
            suffix={
              query ? (
                <IconButton label="清除" size="sm" noTooltip onClick={() => setQuery('')}>
                  <X />
                </IconButton>
              ) : undefined
            }
          />
          {mode === 'title' ? (
            projects.length > 0 && (activeProjects.length > 0 || project !== 'all') && (
              <div className={s.filters}>
                <select
                  className={s.filterSelect}
                  aria-label="项目"
                  value={String(project)}
                  onChange={e => setProject(e.target.value === 'all' || e.target.value === 'none' ? e.target.value : Number(e.target.value))}
                >
                  <option value="all">全部项目</option>
                  {activeProjects.map(p => <option key={p.id} value={String(p.id)}>{p.name}</option>)}
                  <option value="none">未归入项目</option>
                </select>
              </div>
            )
          ) : (
            <div className={s.modeRow}>
              <span>按意思和关键词检索正文。</span>
              <button type="button" onClick={() => setMode('title')}>
                回到列表
              </button>
            </div>
          )}
        </div>

        {mode === 'title' && (
          <div className={s.treeToolbar} role="toolbar" aria-label="目录操作">
            <IconButton label="新建 Markdown 文档" size="sm" onClick={() => void handleCreateMarkdown('')}>
              <SquarePen />
            </IconButton>
            <IconButton label="新建文件夹" size="sm" onClick={() => openNewFolderDialog('')}>
              <FolderPlus />
            </IconButton>
            <Menu
              side="bottom"
              align="start"
              trigger={
                <IconButton label="上传资料" size="sm">
                  <Upload />
                </IconButton>
              }
              items={[
                {
                  key: 'upload-files',
                  label: '上传资料',
                  icon: <FileUp />,
                  onSelect: () => fileRef.current?.click(),
                },
                {
                  key: 'upload-folder',
                  label: '上传文件夹',
                  icon: <FolderUp />,
                  onSelect: () => folderRef.current?.click(),
                },
                ...(nativeShell
                  ? [{
                      key: 'import-pdf-native',
                      label: '导入 PDF（App 内直接提取）',
                      icon: <FileUp />,
                      onSelect: () => {
                        if (!postNative('pdfImport')) toast.error('当前环境不支持 App 内导入')
                      },
                    }]
                  : []),
              ]}
            />
            <IconButton label="网址导入" size="sm" onClick={() => setUrlDialogOpen(true)}>
              <Link2 />
            </IconButton>
            <IconButton label="搜索论文" size="sm" onClick={() => setPaperSearchOpen(true)}>
              <BookOpen />
            </IconButton>
            {folderTree.allFolders.length > 0 && (
              <IconButton label={allExpanded ? '全部折叠' : '全部展开'} size="sm" onClick={toggleExpandAll}>
                {allExpanded ? <ChevronsDownUp /> : <ChevronsUpDown />}
              </IconButton>
            )}
            <span className={s.treeToolbarEnd}>
              <Menu
                side="bottom"
                align="end"
                minWidth={210}
                trigger={
                  <IconButton
                    label={`默认排序方式：${defaultSortOption.label}`}
                    size="sm"
                    active={defaultSort !== 'name_asc'}
                  >
                    <ArrowUpDown strokeWidth={1.5} />
                  </IconButton>
                }
                items={[
                  { key: 'default-sort-label', type: 'label', label: '默认排序方式' },
                  ...buildGroupedSortMenuEntries('default-sort', defaultSort, mode => {
                    void lib.setSortPreference('', mode)
                  }),
                ]}
              />
              {items.length > 0 && (
                <IconButton
                  label={bulkMode ? '收起批量操作' : '批量操作'}
                  size="sm"
                  active={bulkMode}
                  onClick={() => {
                    setBulkMode(value => !value)
                    setBulkSelected([])
                  }}
                >
                  <ListChecks />
                </IconButton>
              )}
            </span>
          </div>
        )}
        <div className={s.shelfScroll}>
          {lib.uploads.length > 0 && (
            <Uploads
              jobs={lib.uploads}
              onDismiss={lib.dismissUpload}
              onCancel={lib.cancelUpload}
              onRetry={id => void handleRetryUpload(id)}
            />
          )}

          {mode === 'content' ? (
            <ContentResults query={query} search={search} onOpen={id => select(id)} />
          ) : lib.list.isLoading ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, padding: '4px 8px' }} aria-busy="true" aria-label="正在加载资料">
              {[0, 1, 2, 3].map(i => (
                <div key={i} style={{ display: 'grid', gridTemplateColumns: '36px 1fr', gap: 12 }}>
                  <Skeleton width={36} height={44} radius={5} />
                  <div>
                    <Skeleton width="80%" height={14} />
                    <Skeleton width="45%" height={11} style={{ marginTop: 8 }} />
                  </div>
                </div>
              ))}
            </div>
          ) : lib.list.isError ? (
            <div style={{ padding: '0 8px' }}>
              <Notice tone="danger" title="资料没能加载" actions={<Button size="sm" onClick={() => void lib.refresh()}>重试</Button>}>
                暂时连不上服务器，请稍后重试。
              </Notice>
            </div>
          ) : items.length === 0 && customFolders.length === 0 ? (
            <Empty
              icon={<Library />}
              title="资料库还是空的"
              body="上传学习资料，教练会结合原文为你讲解与出题。"
              actions={
                <>
                  <Button variant="primary" icon={<SquarePen />} onClick={() => void handleCreateMarkdown('')}>
                    新建 Markdown 文档
                  </Button>
                  <Button variant="secondary" icon={<FileUp />} onClick={() => fileRef.current?.click()}>
                    上传资料或 ZIP
                  </Button>
                  <Button variant="ghost" icon={<FolderUp />} onClick={() => folderRef.current?.click()}>
                    选择文件夹
                  </Button>
                  <Button variant="ghost" icon={<Link2 />} onClick={() => setUrlDialogOpen(true)}>
                    网址导入
                  </Button>
                  <Button variant="ghost" icon={<BookOpen />} onClick={() => setPaperSearchOpen(true)}>
                    搜索论文
                  </Button>
                </>
              }
            />
          ) : !useHierarchy && shown.length === 0 ? (
            <Empty
              icon={<Search />}
              title="没有符合条件的资料"
              body={query ? '标题里没有这个词。想找正文里的内容，可以切换到正文搜索。' : '换一个筛选条件看看。'}
              actions={
                <>
                  {query && (
                    <Button size="sm" variant="secondary" icon={<TextSearch />} onClick={() => setMode('content')}>
                      搜正文
                    </Button>
                  )}
                  {filtered && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => {
                        setQuery('')
                        setProject('all')
                      }}
                    >
                      清除筛选
                    </Button>
                  )}
                </>
              }
            />
          ) : useHierarchy ? (
            <div className={s.treeWrap}>
              {draggingMaterialId != null && (
                <div
                  className={s.treeRootDrop}
                  data-drop={dropFolderPath === '' || undefined}
                  onDragOver={e => {
                    e.preventDefault()
                    setDropFolderPath('')
                  }}
                  onDragLeave={() => setDropFolderPath(null)}
                  onDrop={e => {
                    e.preventDefault()
                    e.stopPropagation()
                    const id = draggingMaterialId
                    setDraggingMaterialId(null)
                    setDropFolderPath(null)
                    if (id != null) void handleDropMaterialToFolder(id, '')
                  }}
                >
                  拖到这里移出文件夹（放到根目录）
                </div>
              )}

              <ul className={s.treeRoot} aria-label="资料目录树">
                {folderTree.folders.map(node => (
                  <MaterialTreeBranch
                    key={node.path}
                    node={node}
                    expandedFolders={expandedFolders}
                    onToggleFolder={toggleFolder}
                    activeFolderMindmap={activeFolderMindmap}
                    onOpenFolderMindmap={openFolderMindmap}
                    selectedId={selected?.id ?? null}
                    semantic={semantic}
                    bulkMode={bulkMode}
                    bulkSelected={bulkSelected}
                    draggingMaterialId={draggingMaterialId}
                    dropFolderPath={dropFolderPath}
                    onOpen={select}
                    onToggleBulk={toggleBulkSelected}
                    onCreateFileInFolder={folderPath => void handleCreateMarkdown(folderPath)}
                    onCreateSubfolder={openNewFolderDialog}
                    onRenameFolder={folderPath => {
                      const leaf = folderPath.split(FOLDER_SEP).filter(Boolean).pop() ?? folderPath
                      setRenamingFolder(folderPath)
                      setRenameFolderName(leaf)
                    }}
                    onMoveFolder={folderPath => {
                      setMovingFolder(folderPath)
                      setMoveFolderCustom('')
                    }}
                    onDeleteFolder={requestDeleteFolder}
                    onMoveMaterial={m => {
                      setMovingMaterials([m])
                      setMoveCustomFolder('')
                    }}
                    onRenameMaterial={m => {
                      setRenamingMaterial(m)
                      setRenameMaterialName(displayTitle(parseMaterialPath(m.title).name))
                    }}
                    onDeleteMaterial={setDeletingMaterial}
                    onOpenQcReport={m => {
                      setQcReportOpen({ id: m.id, title: displayTitle(parseMaterialPath(m.title).name) })
                    }}
                    onDragStartMaterial={setDraggingMaterialId}
                    onDragEndMaterial={() => {
                      setDraggingMaterialId(null)
                      setDropFolderPath(null)
                    }}
                    autoFiledFolders={autoFiledFolders}
                    sortPreferences={lib.sortPreferences}
                    onSetFolderSort={(folderPath, sortMode) => void lib.setSortPreference(folderPath, sortMode)}
                    onDragOverFolder={(e, folderPath) => {
                      if (draggingMaterialId == null) return
                      e.preventDefault()
                      setDropFolderPath(folderPath)
                    }}
                    onDragLeaveFolder={() => setDropFolderPath(null)}
                    onDropOnFolder={(e, folderPath) => {
                      if (draggingMaterialId == null) return
                      e.preventDefault()
                      e.stopPropagation()
                      const id = draggingMaterialId
                      setDraggingMaterialId(null)
                      setDropFolderPath(null)
                      void handleDropMaterialToFolder(id, folderPath)
                    }}
                  />
                ))}
                {folderTree.files.map(m => (
                  <TreeFileRow
                    key={m.id}
                    material={m}
                    semantic={semantic}
                    current={m.id === selected?.id}
                    bulkMode={bulkMode}
                    bulkChecked={bulkSelected.includes(m.id)}
                    dragging={draggingMaterialId === m.id}
                    onOpen={() => select(m.id)}
                    onToggleBulk={checked => toggleBulkSelected(m.id, checked)}
                    onNewDoc={() => void handleCreateMarkdown(parseMaterialPath(m.title).folder)}
                    onRename={() => {
                      setRenamingMaterial(m)
                      setRenameMaterialName(displayTitle(parseMaterialPath(m.title).name))
                    }}
                    onMove={() => {
                      setMovingMaterials([m])
                      setMoveCustomFolder('')
                    }}
                    onDelete={() => setDeletingMaterial(m)}
                    onOpenQcReport={() => setQcReportOpen({ id: m.id, title: displayTitle(parseMaterialPath(m.title).name) })}
                    onDragStart={e => {
                      if (bulkMode) return
                      setDraggingMaterialId(m.id)
                      e.dataTransfer.effectAllowed = 'move'
                      e.dataTransfer.setData(MAIEUTOR_MATERIAL_DRAG_MIME, String(m.id))
                      e.dataTransfer.setData('text/plain', String(m.id))
                    }}
                    onDragEnd={() => {
                      setDraggingMaterialId(null)
                      setDropFolderPath(null)
                    }}
                  />
                ))}
              </ul>
            </div>
          ) : (
            <ul className={s.shelfList}>
              {visibleFiles.map(m => (
                <li
                  key={m.id}
                  className={bulkMode ? s.bulkItem : s.fileItemRow}
                  draggable={!bulkMode}
                  data-dragging={draggingMaterialId === m.id || undefined}
                  onDragStart={e => {
                    if (bulkMode) return
                    setDraggingMaterialId(m.id)
                    e.dataTransfer.effectAllowed = 'move'
                    e.dataTransfer.setData(MAIEUTOR_MATERIAL_DRAG_MIME, String(m.id))
                    e.dataTransfer.setData('text/plain', String(m.id))
                  }}
                  onDragEnd={() => {
                    setDraggingMaterialId(null)
                    setDropFolderPath(null)
                  }}
                >
                  {bulkMode && (
                    <label className={s.bulkPick} title={'选择 ' + displayTitle(m.title)}>
                      <input
                        type="checkbox"
                        aria-label={'选择资料：' + displayTitle(m.title)}
                        checked={bulkSelected.includes(m.id)}
                        onChange={event => toggleBulkSelected(m.id, event.target.checked)}
                      />
                    </label>
                  )}
                  <Book
                    material={m}
                    label={displayTitle(m.title)}
                    semantic={semantic}
                    current={m.id === selected?.id}
                    onOpen={() => select(m.id)}
                  />
                  {!bulkMode && (
                    <span className={s.treeRowActions}>
                      {m.extraction_report && (
                        <button
                          type="button"
                          className={s.treeRowActionBtn}
                          aria-label={`查看「${displayTitle(m.title)}」的解析质检报告`}
                          title="查看解析质检"
                          onClick={() => setQcReportOpen({ id: m.id, title: displayTitle(m.title) })}
                        >
                          <FileSearch />
                        </button>
                      )}
                      <Menu
                        side="right"
                        align="start"
                        trigger={
                          <button
                            type="button"
                            className={s.treeRowMore}
                            aria-label={`管理资料：${displayTitle(m.title)}`}
                          >
                            <MoreHorizontal />
                          </button>
                        }
                        items={[
                          {
                            key: 'new-file',
                            label: '新建文档',
                            icon: <FilePlus2 />,
                            onSelect: () => void handleCreateMarkdown(parseMaterialPath(m.title).folder),
                          },
                          {
                            key: 'rename',
                            label: '重命名',
                            icon: <Pencil />,
                            onSelect: () => {
                              setRenamingMaterial(m)
                              setRenameMaterialName(displayTitle(parseMaterialPath(m.title).name))
                            },
                          },
                          {
                            key: 'move',
                            label: '移动到文件夹',
                            icon: <FolderInput />,
                            onSelect: () => {
                              setMovingMaterials([m])
                              setMoveCustomFolder('')
                            },
                          },
                          { key: 'sep', type: 'separator' },
                          {
                            key: 'delete',
                            label: '删除资料',
                            icon: <Trash2 />,
                            tone: 'danger',
                            onSelect: () => setDeletingMaterial(m),
                          },
                        ]}
                      />
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
          {items.length >= MATERIAL_LIMIT && mode === 'title' && <p className={s.shelfNote}>只显示最近加入的 {MATERIAL_LIMIT} 份资料。</p>}
          {bulkMode && mode === 'title' && (
            <Suspense fallback={<Skeleton height={44} radius={10} />}>
              <MaterialBulkTools
                selectedIds={bulkSelected}
                visibleIds={visibleFiles.map(m => m.id)}
                onToggleMode={() => {
                  setBulkMode(false)
                  setBulkSelected([])
                }}
                onSelectVisible={() => setBulkSelected(visibleFiles.map(m => m.id))}
                onClear={() => setBulkSelected([])}
                onRequestMove={() => {
                  const targets = items.filter(m => bulkSelected.includes(m.id))
                  if (targets.length) {
                    setMovingMaterials(targets)
                    setMoveCustomFolder('')
                  }
                }}
                onBatchDelete={async ids => {
                  await lib.removeMany(ids)
                  if (selected && ids.includes(selected.id)) select(null)
                  setBulkSelected([])
                }}
              />
            </Suspense>
          )}
        </div>

        {dragging && (
          <div className={s.drop} aria-hidden>
            <span>
              <FileUp />
              松开即可上传文件、文件夹或 ZIP（自动保留目录层级）
            </span>
          </div>
        )}
      </aside>

      {activeFolderMindmap ? (
        <Suspense fallback={<section className={s.reader}><div className={s.blank}><Skeleton height={360} radius={12} /></div></section>}>
          <FolderMindmapView
            folderPath={activeFolderMindmap}
            onBack={closeFolderMindmap}
            onOpenMaterial={id => select(id)}
          />
        </Suspense>
      ) : selected ? (
        <Suspense fallback={<section className={s.reader}><div className={s.blank}><Skeleton height={360} radius={12} /></div></section>}>
          <MaterialReader
            key={selected.id}
            material={selected}
            projects={projects}
            semanticAvailable={semantic}
            initialEditing={selected.id === pendingEditId}
            onConsumedInitialEdit={() => setPendingEditId(null)}
            onSave={lib.saveMaterial}
            onBack={() => select(null)}
            onRemove={async m => {
              await lib.remove(m)
              select(null)
            }}
            onRetryIndex={lib.retryIndex}
            onSetProjects={lib.setProjects}
            onStartLearning={lib.startLearning}
            onSearchContent={q => {
              setMode('content')
              setQuery(q)
            }}
          />
        </Suspense>
      ) : (
        <section className={s.reader}>
          <div className={s.blank}>
            {items.length > 0 ? (
              <Empty icon={<Library />} title="选一份资料开始读" body="读的时候可以随时问教练，或者让它按这份资料出题、排计划。" />
            ) : (
              <Empty
                icon={<MessageSquareText />}
                title="资料是教练回答的依据"
                body="有了资料，教练的每个回答都能标出出处，你可以随时点开核对原文。"
                actions={
                  <Button variant="ghost" onClick={() => navigate('/coach')}>
                    先去和教练聊聊
                  </Button>
                }
              />
            )}
          </div>
        </section>
      )}

      <Dialog
        open={newFolderOpen}
        onOpenChange={open => {
          setNewFolderOpen(open)
          if (!open) {
            setNewFolderParent('')
            setNewFolderName('')
          }
        }}
        title={newFolderParent ? '新建子文件夹' : '新建资料文件夹'}
        description={
          newFolderParent
            ? `在「${newFolderParent}」下创建子文件夹，可用 / 创建多级路径。`
            : '例如：Agent 学习、RAG 论文、Python 源码。可用 / 创建多级路径。'
        }
        footer={
          <>
            <Button variant="secondary" onClick={() => setNewFolderOpen(false)}>
              取消
            </Button>
            <Button disabled={!normalizeFolderPath(newFolderName)} onClick={createFolder}>
              创建文件夹
            </Button>
          </>
        }
      >
        <Input
          autoFocus
          placeholder="例如：Agent 学习"
          aria-label="文件夹名称"
          value={newFolderName}
          onChange={e => setNewFolderName(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter') createFolder()
          }}
        />
      </Dialog>

      <Dialog
        open={!!renamingMaterial}
        onOpenChange={open => {
          if (!open) {
            setRenamingMaterial(null)
            setRenameMaterialName('')
          }
        }}
        title="重命名资料"
        description={
          renamingMaterial
            ? parseMaterialPath(renamingMaterial.title).folder || '资料库根目录'
            : undefined
        }
        footer={
          <>
            <Button variant="secondary" onClick={() => setRenamingMaterial(null)}>
              取消
            </Button>
            <Button disabled={!renameMaterialName.trim()} onClick={() => void submitRenameMaterial()}>
              保存名称
            </Button>
          </>
        }
      >
        <Input
          autoFocus
          placeholder="输入新名称"
          aria-label="资料名称"
          value={renameMaterialName}
          onChange={e => setRenameMaterialName(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter') void submitRenameMaterial()
          }}
        />
      </Dialog>

      <Dialog
        open={!!renamingFolder}
        onOpenChange={open => {
          if (!open) {
            setRenamingFolder(null)
            setRenameFolderName('')
          }
        }}
        title="重命名文件夹"
        description={renamingFolder ?? undefined}
        footer={
          <>
            <Button variant="secondary" onClick={() => setRenamingFolder(null)}>
              取消
            </Button>
            <Button disabled={!normalizeFolderPath(renameFolderName)} onClick={() => void submitRenameFolder()}>
              保存名称
            </Button>
          </>
        }
      >
        <Input
          autoFocus
          placeholder="输入新文件夹名"
          aria-label="新文件夹名称"
          value={renameFolderName}
          onChange={e => setRenameFolderName(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter') void submitRenameFolder()
          }}
        />
      </Dialog>

      <Dialog
        open={!!movingFolder}
        onOpenChange={open => {
          if (!open) {
            setMovingFolder(null)
            setMoveFolderCustom('')
          }
        }}
        title="移动文件夹"
        description={movingFolder ?? undefined}
      >
        {movingFolder && (() => {
          const segs = movingFolder.split(FOLDER_SEP).filter(Boolean)
          const currentParent = segs.slice(0, -1).join(FOLDER_SEP)
          const validTargets = folderTree.allFolders.filter(
            p => p !== movingFolder && !p.startsWith(`${movingFolder}${FOLDER_SEP}`),
          )
          return (
            <div className={s.moveDialogBody}>
              <div className={s.moveFolderList}>
                <button
                  type="button"
                  className={s.moveFolderOption}
                  disabled={currentParent === ''}
                  onClick={() => void submitMoveFolder('')}
                >
                  <Library size={14} aria-hidden="true" />
                  <span>资料库根目录（顶层）</span>
                </button>
                {validTargets.map(folderPath => (
                  <button
                    key={folderPath}
                    type="button"
                    className={s.moveFolderOption}
                    disabled={folderPath === currentParent}
                    onClick={() => void submitMoveFolder(folderPath)}
                  >
                    <Folder size={14} aria-hidden="true" />
                    <span>{folderPath}</span>
                  </button>
                ))}
              </div>
              <div className={s.moveNewRow}>
                <Input
                  size="sm"
                  placeholder="或输入新目标父文件夹名"
                  aria-label="新父文件夹路径"
                  value={moveFolderCustom}
                  onChange={e => setMoveFolderCustom(e.target.value)}
                  onKeyDown={e => {
                    if (e.key !== 'Enter') return
                    const clean = normalizeFolderPath(moveFolderCustom)
                    if (!clean) return
                    saveCustomFolders([...customFolders, clean])
                    void submitMoveFolder(clean)
                  }}
                />
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={!normalizeFolderPath(moveFolderCustom)}
                  onClick={() => {
                    const clean = normalizeFolderPath(moveFolderCustom)
                    if (!clean) return
                    saveCustomFolders([...customFolders, clean])
                    void submitMoveFolder(clean)
                  }}
                >
                  新建并移入
                </Button>
              </div>
            </div>
          )
        })()}
      </Dialog>

      <Confirm
        open={!!deletingFolder}
        onOpenChange={open => {
          if (!open) setDeletingFolder(null)
        }}
        tone="danger"
        title={deletingFolder ? `删除文件夹「${deletingFolder.name}」？` : '删除文件夹？'}
        description={
          deletingFolder
            ? `文件夹内共 ${deletingFolder.totalCount} 份资料及检索索引将一并删除，无法恢复。你的笔记、学习目标和任务都会保留。`
            : ''
        }
        confirmLabel="删除"
        onConfirm={async () => {
          if (!deletingFolder) return
          const targetPath = deletingFolder.path
          const targets = items.filter(m => {
            const folder = parseMaterialPath(m.title).folder
            return folder === targetPath || folder.startsWith(`${targetPath}${FOLDER_SEP}`)
          })
          if (targets.length > 0) {
            await lib.removeMany(targets.map(m => m.id))
            if (selected && targets.some(m => m.id === selected.id)) select(null)
          }
          removeCustomFolder(targetPath)
          setDeletingFolder(null)
        }}
      />

      <Dialog
        open={!!movingMaterials?.length}
        onOpenChange={open => {
          if (!open) {
            setMovingMaterials(null)
            setMoveCustomFolder('')
          }
        }}
        title={
          movingMaterials && movingMaterials.length > 1
            ? `移动选中的 ${movingMaterials.length} 份资料到文件夹`
            : '移动到文件夹'
        }
        description={
          movingMaterials && movingMaterials.length === 1
            ? parseMaterialPath(movingMaterials[0].title).name
            : '选择目标文件夹，或输入新文件夹名称。'
        }
      >
        <div className={s.moveDialogBody}>
          <div className={s.moveFolderList}>
            <button
              type="button"
              className={s.moveFolderOption}
              disabled={
                !movingMaterials?.length ||
                (movingMaterials.length === 1 && parseMaterialPath(movingMaterials[0].title).folder === '')
              }
              onClick={async () => {
                if (!movingMaterials?.length) return
                await lib.moveManyToFolder(movingMaterials, '')
                setMovingMaterials(null)
                setBulkSelected([])
              }}
            >
              <Library size={14} aria-hidden="true" />
              <span>资料库根目录（未分类）</span>
            </button>
            {folderTree.allFolders.map(folderPath => (
              <button
                key={folderPath}
                type="button"
                className={s.moveFolderOption}
                disabled={
                  !movingMaterials?.length ||
                  (movingMaterials.length === 1 && parseMaterialPath(movingMaterials[0].title).folder === folderPath)
                }
                onClick={async () => {
                  if (!movingMaterials?.length) return
                  await lib.moveManyToFolder(movingMaterials, folderPath)
                  setMovingMaterials(null)
                  setBulkSelected([])
                }}
              >
                <Folder size={14} aria-hidden="true" />
                <span>{folderPath}</span>
              </button>
            ))}
          </div>
          <div className={s.moveNewRow}>
            <Input
              size="sm"
              placeholder="或输入新文件夹名，如：Agent 学习"
              aria-label="新目标文件夹"
              value={moveCustomFolder}
              onChange={e => setMoveCustomFolder(e.target.value)}
              onKeyDown={async e => {
                if (e.key !== 'Enter' || !movingMaterials?.length) return
                const clean = normalizeFolderPath(moveCustomFolder)
                if (!clean) return
                saveCustomFolders([...customFolders, clean])
                await lib.moveManyToFolder(movingMaterials, clean)
                setMovingMaterials(null)
                setMoveCustomFolder('')
                setBulkSelected([])
              }}
            />
            <Button
              size="sm"
              variant="secondary"
              disabled={!normalizeFolderPath(moveCustomFolder)}
              onClick={async () => {
                if (!movingMaterials?.length) return
                const clean = normalizeFolderPath(moveCustomFolder)
                if (!clean) return
                saveCustomFolders([...customFolders, clean])
                await lib.moveManyToFolder(movingMaterials, clean)
                setMovingMaterials(null)
                setMoveCustomFolder('')
                setBulkSelected([])
              }}
            >
              新建并移入
            </Button>
          </div>
        </div>
      </Dialog>

      <Confirm
        open={!!deletingMaterial}
        onOpenChange={open => {
          if (!open) setDeletingMaterial(null)
        }}
        tone="danger"
        title="删除这份资料？"
        description={
          deletingMaterial
            ? `「${parseMaterialPath(deletingMaterial.title).name}」及其检索索引和章节将被删除，无法恢复。你的笔记、学习目标和任务都会保留。`
            : ''
        }
        confirmLabel="删除"
        onConfirm={async () => {
          if (!deletingMaterial) return
          const target = deletingMaterial
          await lib.remove(target)
          if (selected?.id === target.id) select(null)
          setDeletingMaterial(null)
        }}
      />

      <UploadProgressDock
        onRetryItem={id => void handleRetryUpload(id)}
        onRetryFailedBatch={() => void handleRetryFailedBatch()}
      />

      <AutoFilingBar
        filingCount={autoFilingCount}
        batch={autoFilingBatch}
        undoingKey={autoFilingUndoing}
        onLocate={handleLocateAutoFiled}
        onReassign={handleReassignAutoFiled}
        onUndoAll={handleUndoAutoFilingAll}
        onUndoItem={handleUndoAutoFilingItem}
        onDismiss={() => setAutoFilingBatch(null)}
      />

      <Dialog
        open={urlDialogOpen}
        onOpenChange={v => !urlImporting && setUrlDialogOpen(v)}
        width={34}
        title="从网页链接导入资料"
        description="粘贴公开的技术文章、文档或论文网页地址，自动剪藏为 Markdown 资料并接入检索。"
        footer={
          <>
            <Button variant="ghost" disabled={urlImporting} onClick={() => setUrlDialogOpen(false)}>
              取消
            </Button>
            <Button variant="primary" loading={urlImporting} disabled={!urlInput.trim()} onClick={() => void submitUrlImport()}>
              抓取并导入
            </Button>
          </>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <Field label="网页地址" htmlFor="material-import-url">
            <Input
              id="material-import-url"
              type="url"
              placeholder="https://example.com/article"
              value={urlInput}
              disabled={urlImporting}
              onChange={e => setUrlInput(e.target.value)}
            />
          </Field>
          <Field label="自定义标题" htmlFor="material-import-title" optional>
            <Input
              id="material-import-title"
              placeholder="留空则自动使用网页标题"
              value={urlTitle}
              disabled={urlImporting}
              onChange={e => setUrlTitle(e.target.value)}
            />
          </Field>
        </div>
      </Dialog>

      <PaperSearchDialog
        open={paperSearchOpen}
        onOpenChange={setPaperSearchOpen}
        onImported={materialId => {
          void refreshList()
          select(materialId)
          setPaperSearchOpen(false)
        }}
      />

      {qcReportOpen && (
        <ExtractionReportDialog
          materialId={qcReportOpen.id}
          materialTitle={qcReportOpen.title}
          open
          onOpenChange={open => {
            if (!open) setQcReportOpen(null)
          }}
        />
      )}
    </div>
  )
}

const UPLOAD_DOCK_AUTO_DISMISS_MS = 3000

function UploadProgressDock({
  onRetryItem,
  onRetryFailedBatch,
}: {
  onRetryItem: (id: string) => void
  onRetryFailedBatch: () => void
}) {
  const batch = useMaterialUploadStore(state => state.uploadBatch)
  const dismiss = useMaterialUploadStore(state => state.dismissUploadBatch)
  const cancel = useMaterialUploadStore(state => state.cancelActiveBatch)
  const [hovered, setHovered] = useState(false)

  useEffect(() => {
    if (!batch || batch.active || batch.failedItems.length > 0 || hovered) return
    const timer = window.setTimeout(() => {
      dismiss()
    }, UPLOAD_DOCK_AUTO_DISMISS_MS)
    return () => window.clearTimeout(timer)
  }, [batch, dismiss, hovered])

  if (!batch) return null

  const skippedItems = batch.skippedItems ?? []
  const percent = batch.total > 0 ? Math.min(100, Math.round((batch.done / batch.total) * 100)) : 100
  const summaryParts = [
    batch.created > 0 ? `新增 ${batch.created} 份` : '',
    batch.duplicates > 0 ? `复用 ${batch.duplicates} 份` : '',
    batch.skipped > 0 ? `跳过 ${batch.skipped} 项` : '',
    batch.failed > 0 ? `失败 ${batch.failed} 项` : '',
  ].filter(Boolean)

  return (
    <aside
      className={s.uploadProgressDock}
      role="status"
      aria-live="polite"
      aria-label="上传进度"
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
    >
      <div className={s.uploadProgressHead}>
        {batch.active ? (
          <Loader2 size={15} className={s.uploadSpinner} aria-hidden="true" />
        ) : batch.cancelled ? (
          <CircleAlert size={15} className={s.uploadCancelledIcon} aria-hidden="true" />
        ) : (
          <CheckCircle2 size={15} className={s.uploadDoneIcon} aria-hidden="true" />
        )}
        <strong>
          {batch.active
            ? batch.phase === 'assets'
              ? '正在关联配图…'
              : `正在导入 (${batch.done} / ${batch.total})`
            : batch.cancelled
              ? '已取消导入'
              : '导入完成'}
        </strong>
        {batch.active ? (
          <button
            type="button"
            className={s.uploadProgressCancel}
            aria-label="取消上传"
            onClick={cancel}
          >
            取消
          </button>
        ) : (
          <button
            type="button"
            className={s.uploadProgressClose}
            aria-label="关闭上传进度"
            onClick={dismiss}
          >
            <X size={14} />
          </button>
        )}
      </div>
      <div className={s.uploadProgressTrack}>
        <div
          className={s.uploadProgressFill}
          style={{ width: `${percent}%` }}
        />
      </div>
      <p className={s.uploadProgressMeta}>
        {batch.active && batch.currentName
          ? batch.currentName
          : summaryParts.join(' · ') || batch.currentName}
      </p>
      {!batch.active && skippedItems.length > 0 && (
        <ul className={s.uploadSkippedList} aria-label="跳过的文件说明">
          {skippedItems.slice(0, 3).map((item, idx) => (
            <li key={`${item.name}-${idx}`} className={s.uploadSkippedRow}>
              <span className={s.uploadSkippedName} title={item.name}>{item.name}</span>
              <span className={s.uploadSkippedReason}>{item.reason}</span>
            </li>
          ))}
          {skippedItems.length > 3 && (
            <li className={s.uploadSkippedMore}>另有 {skippedItems.length - 3} 项已跳过</li>
          )}
        </ul>
      )}
      {!batch.active && batch.failedItems.length > 0 && (
        <>
          <ul className={s.uploadFailedList}>
            {batch.failedItems.map(item => (
              <li key={item.id} className={s.uploadFailedRow}>
                <div className={s.uploadFailedInfo}>
                  <span className={s.uploadFailedName}>{item.name}</span>
                  <span className={s.uploadFailedError}>{item.error}</span>
                </div>
                <IconButton label={`重试上传 ${item.name}`} size="sm" onClick={() => onRetryItem(item.id)}>
                  <RefreshCw />
                </IconButton>
              </li>
            ))}
          </ul>
          <div className={s.uploadProgressActions}>
            <Button size="sm" variant="secondary" icon={<RefreshCw />} onClick={onRetryFailedBatch}>
              重试失败项（{batch.failedItems.length}）
            </Button>
          </div>
        </>
      )}
    </aside>
  )
}

function MaterialTreeBranch({
  node,
  expandedFolders,
  onToggleFolder,
  activeFolderMindmap,
  onOpenFolderMindmap,
  selectedId,
  semantic,
  bulkMode,
  bulkSelected,
  draggingMaterialId,
  dropFolderPath,
  onOpen,
  onToggleBulk,
  onCreateFileInFolder,
  onCreateSubfolder,
  onRenameFolder,
  onMoveFolder,
  onDeleteFolder,
  onMoveMaterial,
  onRenameMaterial,
  onDeleteMaterial,
  onOpenQcReport,
  onDragStartMaterial,
  onDragEndMaterial,
  onDragOverFolder,
  onDragLeaveFolder,
  onDropOnFolder,
  sortPreferences,
  onSetFolderSort,
  autoFiledFolders,
}: {
  node: MaterialTreeNode<MaterialItem>
  expandedFolders: Set<string>
  onToggleFolder: (path: string) => void
  activeFolderMindmap: string | null
  onOpenFolderMindmap: (path: string) => void
  selectedId: number | null
  semantic: boolean
  bulkMode: boolean
  bulkSelected: number[]
  draggingMaterialId: number | null
  dropFolderPath: string | null
  onOpen: (id: number) => void
  onToggleBulk: (id: number, checked: boolean) => void
  onCreateFileInFolder: (path: string) => void
  onCreateSubfolder: (path: string) => void
  onRenameFolder: (path: string) => void
  onMoveFolder: (path: string) => void
  onDeleteFolder: (node: MaterialTreeNode<MaterialItem>) => void
  onMoveMaterial: (m: MaterialItem) => void
  onRenameMaterial: (m: MaterialItem) => void
  onDeleteMaterial: (m: MaterialItem) => void
  onOpenQcReport: (m: MaterialItem) => void
  onDragStartMaterial: (id: number) => void
  onDragEndMaterial: () => void
  onDragOverFolder: (e: DragEvent, folderPath: string) => void
  onDragLeaveFolder: () => void
  onDropOnFolder: (e: DragEvent, folderPath: string) => void
  sortPreferences: MaterialSortPreferences
  onSetFolderSort: (folderPath: string, sortMode: MaterialSortMode | 'inherit' | null) => void
  autoFiledFolders: Set<string>
}) {
  const expanded = expandedFolders.has(node.path)
  const explicitSort = sortPreferences.folder_sorts[node.path]
  const parentPath = node.path.split(FOLDER_SEP).slice(0, -1).join(FOLDER_SEP)
  const inheritedSortOption = getMaterialSortOption(resolveFolderSortMode(parentPath, sortPreferences))
  return (
    <li className={s.treeBranch}>
      <div
        className={s.treeFolderRow}
        data-drop={dropFolderPath === node.path || undefined}
        data-auto-filed={autoFiledFolders.has(node.path) ? 'true' : undefined}
        data-mindmap-active={activeFolderMindmap === node.path || undefined}
        onDragOver={e => onDragOverFolder(e, node.path)}
        onDragLeave={onDragLeaveFolder}
        onDrop={e => onDropOnFolder(e, node.path)}
      >
        <button
          type="button"
          className={s.treeFolderBtn}
          aria-expanded={expanded}
          onClick={() => onToggleFolder(node.path)}
        >
          <ChevronRight
            size={14}
            className={s.treeChevron}
            data-expanded={expanded || undefined}
            aria-hidden="true"
          />
          <span className={s.treeFolderName}>{node.name}</span>
          <span className={s.treeCount}>{node.totalCount}</span>
        </button>
        {!bulkMode && (
          <span className={s.treeRowActions}>
            <button
              type="button"
              className={s.treeRowActionBtn}
              aria-label={trf('打开「{0}」文件夹思维导图', [node.name])}
              title={tr('文件夹思维导图')}
              onClick={e => {
                e.stopPropagation()
                onOpenFolderMindmap(node.path)
              }}
            >
              <GitBranch />
            </button>
            <button
              type="button"
              className={s.treeRowActionBtn}
              aria-label={`在「${node.name}」下新建文档`}
              title="新建 Markdown 文档"
              onClick={e => {
                e.stopPropagation()
                onCreateFileInFolder(node.path)
              }}
            >
              <Plus />
            </button>
            <Menu
              side="right"
              align="start"
              minWidth={210}
              trigger={
                <button
                  type="button"
                  className={s.treeRowMore}
                  aria-label={`管理文件夹：${node.name}`}
                >
                  <MoreHorizontal />
                </button>
              }
              items={[
                {
                  key: 'folder-mindmap',
                  label: tr('文件夹思维导图'),
                  icon: <GitBranch />,
                  onSelect: () => onOpenFolderMindmap(node.path),
                },
                {
                  key: 'new-file',
                  label: '新建文档',
                  icon: <FilePlus2 />,
                  onSelect: () => onCreateFileInFolder(node.path),
                },
                {
                  key: 'new-subfolder',
                  label: '新建子文件夹',
                  icon: <FolderPlus />,
                  onSelect: () => onCreateSubfolder(node.path),
                },
                {
                  key: 'rename',
                  label: '重命名文件夹',
                  icon: <Pencil />,
                  onSelect: () => onRenameFolder(node.path),
                },
                {
                  key: 'move',
                  label: '移动文件夹',
                  icon: <FolderInput />,
                  onSelect: () => onMoveFolder(node.path),
                },
                { key: 'sort-sep', type: 'separator' },
                { key: 'sort-label', type: 'label', label: '当前文件夹排序' },
                {
                  key: 'sort-inherit',
                  label: `跟随默认（${inheritedSortOption.shortLabel}）`,
                  icon: !explicitSort ? (
                    <Check strokeWidth={1.75} className={s.sortCheckIcon} />
                  ) : (
                    <span className={s.sortCheckSpacer} aria-hidden />
                  ),
                  onSelect: () => {
                    if (explicitSort) onSetFolderSort(node.path, 'inherit')
                  },
                },
                ...buildGroupedSortMenuEntries('sort', explicitSort ?? null, mode => {
                  onSetFolderSort(node.path, mode)
                }),
                { key: 'sep', type: 'separator' },
                {
                  key: 'delete',
                  label: '删除文件夹',
                  icon: <Trash2 />,
                  tone: 'danger',
                  onSelect: () => onDeleteFolder(node),
                },
              ]}
            />
          </span>
        )}
      </div>

      {expanded && (
        <ul className={s.treeChildren}>
          {node.children.map(child => (
            <MaterialTreeBranch
              key={child.path}
              node={child}
              expandedFolders={expandedFolders}
              onToggleFolder={onToggleFolder}
              activeFolderMindmap={activeFolderMindmap}
              onOpenFolderMindmap={onOpenFolderMindmap}
              selectedId={selectedId}
              semantic={semantic}
              bulkMode={bulkMode}
              bulkSelected={bulkSelected}
              draggingMaterialId={draggingMaterialId}
              dropFolderPath={dropFolderPath}
              onOpen={onOpen}
              onToggleBulk={onToggleBulk}
              onCreateFileInFolder={onCreateFileInFolder}
              onCreateSubfolder={onCreateSubfolder}
              onRenameFolder={onRenameFolder}
              onMoveFolder={onMoveFolder}
              onDeleteFolder={onDeleteFolder}
              onMoveMaterial={onMoveMaterial}
              onRenameMaterial={onRenameMaterial}
              onDeleteMaterial={onDeleteMaterial}
              onOpenQcReport={onOpenQcReport}
              onDragStartMaterial={onDragStartMaterial}
              onDragEndMaterial={onDragEndMaterial}
              onDragOverFolder={onDragOverFolder}
              onDragLeaveFolder={onDragLeaveFolder}
              onDropOnFolder={onDropOnFolder}
              sortPreferences={sortPreferences}
              onSetFolderSort={onSetFolderSort}
              autoFiledFolders={autoFiledFolders}
            />
          ))}
          {node.files.map(m => (
            <TreeFileRow
              key={m.id}
              material={m}
              semantic={semantic}
              current={m.id === selectedId}
              bulkMode={bulkMode}
              bulkChecked={bulkSelected.includes(m.id)}
              dragging={draggingMaterialId === m.id}
              onOpen={() => onOpen(m.id)}
              onToggleBulk={checked => onToggleBulk(m.id, checked)}
              onNewDoc={() => onCreateFileInFolder(node.path)}
              onRename={() => onRenameMaterial(m)}
              onMove={() => onMoveMaterial(m)}
              onDelete={() => onDeleteMaterial(m)}
              onDragStart={e => {
                if (bulkMode) return
                onDragStartMaterial(m.id)
                e.dataTransfer.effectAllowed = 'move'
                e.dataTransfer.setData(MAIEUTOR_MATERIAL_DRAG_MIME, String(m.id))
                e.dataTransfer.setData('text/plain', String(m.id))
              }}
              onDragEnd={onDragEndMaterial}
              onOpenQcReport={() => onOpenQcReport(m)}
            />
          ))}
          {node.children.length === 0 && node.files.length === 0 && (
            <li className={s.treeEmptyHint}>空文件夹</li>
          )}
        </ul>
      )}
    </li>
  )
}

function TreeFileRow({
  material,
  semantic,
  current,
  bulkMode,
  bulkChecked,
  dragging,
  onOpen,
  onToggleBulk,
  onNewDoc,
  onRename,
  onMove,
  onDelete,
  onDragStart,
  onDragEnd,
  onOpenQcReport,
}: {
  material: MaterialItem
  semantic: boolean
  current: boolean
  bulkMode: boolean
  bulkChecked: boolean
  dragging: boolean
  onOpen: () => void
  onToggleBulk: (checked: boolean) => void
  onNewDoc: () => void
  onRename: () => void
  onMove: () => void
  onDelete: () => void
  onDragStart: (e: DragEvent<HTMLLIElement>) => void
  onDragEnd: () => void
  onOpenQcReport: () => void
}) {
  const kind = kindOf(material)
  const ready = readinessOf(material, semantic)
  const fileName = displayTitle(parseMaterialPath(material.title).name)
  const extBadge = kind === 'md' ? '' : KIND_META[kind].short
  const hasReport = !!material.extraction_report
  return (
    <li
      className={s.treeFileRow}
      draggable={!bulkMode}
      data-dragging={dragging || undefined}
      onDragStart={onDragStart}
      onDragEnd={onDragEnd}
    >
      {bulkMode && (
        <label className={s.treeBulkPick} title={'选择 ' + fileName}>
          <input
            type="checkbox"
            aria-label={'选择资料：' + fileName}
            checked={bulkChecked}
            onChange={e => onToggleBulk(e.target.checked)}
          />
        </label>
      )}
      <button
        type="button"
        className={s.treeFileBtn}
        aria-current={current || undefined}
        title={fileName}
        onClick={onOpen}
      >
        {(ready.key === 'indexing' || ready.key === 'failed') && (
          <i className={s.treeStatusDot} data-tone={ready.tone} aria-label={ready.label} />
        )}
        <span className={s.treeFileTitle}>{fileName}</span>
        {material.doc_role === 'exam' && (
          <span className={s.treeFileRoleTag}>{tr('试卷')}</span>
        )}
        {extBadge && <span className={s.treeFileExt}>{extBadge}</span>}
      </button>
      {!bulkMode && (
        <span className={s.treeRowActions}>
          {hasReport && (
            <button
              type="button"
              className={s.treeRowActionBtn}
              aria-label={`查看「${fileName}」的解析质检报告`}
              title="查看解析质检"
              onClick={onOpenQcReport}
            >
              <FileSearch />
            </button>
          )}
          <Menu
            side="right"
            align="start"
            trigger={
              <button
                type="button"
                className={s.treeRowMore}
                aria-label={`管理资料：${fileName}`}
              >
                <MoreHorizontal />
              </button>
            }
            items={[
              {
                key: 'new-file',
                label: '新建文档',
                icon: <FilePlus2 />,
                onSelect: onNewDoc,
              },
              {
                key: 'rename',
                label: '重命名',
                icon: <Pencil />,
                onSelect: onRename,
              },
              {
                key: 'move',
                label: '移动到文件夹',
                icon: <FolderInput />,
                onSelect: onMove,
              },
              { key: 'sep', type: 'separator' },
              {
                key: 'delete',
                label: '删除资料',
                icon: <Trash2 />,
                tone: 'danger',
                onSelect: onDelete,
              },
            ]}
          />
        </span>
      )}
    </li>
  )
}

function Book({
  material,
  label,
  semantic,
  current,
  onOpen,
}: {
  material: MaterialItem
  label?: string
  semantic: boolean
  current: boolean
  onOpen: () => void
}) {
  const kind = kindOf(material)
  const ready = readinessOf(material, semantic)
  return (
    <button type="button" className={s.book} aria-current={current || undefined} onClick={onOpen}>
      <span className={s.spine} data-kind={kind} aria-hidden>
        {KIND_META[kind].short}
      </span>
      <span className={s.bookText}>
        <span className={s.bookTitle}>{label ?? displayTitle(material.title)}</span>
        <span className={s.bookMeta}>
          <span className={s.ready} data-tone={ready.tone}>
            <i aria-hidden />
            {ready.label}
          </span>
          <span>{shortDate(material.created_at)}</span>
        </span>
        {ready.key === 'indexing' && (
          <span className={s.bookIndexTrack} aria-hidden="true">
            <span
              className={
                ready.progress?.percent != null
                  ? s.indexProgressFill
                  : `${s.indexProgressFill} ${s.indexProgressIndeterminate}`
              }
              style={ready.progress?.percent != null ? { width: `${ready.progress.percent}%` } : undefined}
            />
          </span>
        )}
      </span>
    </button>
  )
}

function Uploads({
  jobs,
  onDismiss,
  onCancel,
  onRetry,
}: {
  jobs: UploadJob[]
  onDismiss: (id: string) => void
  onCancel: (id: string) => void
  onRetry: (id: string) => void
}) {
  return (
    <ul className={s.shelfList} style={{ marginBottom: 8 }} aria-live="polite">
      {jobs.map(j => (
        <li key={j.id} className={s.uploading}>
          <span className={s.spine} data-kind="other" aria-hidden>
            {j.state === 'failed' ? '!' : '···'}
          </span>
          <span style={{ minWidth: 0, display: 'grid', gridTemplateColumns: 'minmax(0,1fr) auto', alignItems: 'center', gap: 6 }}>
            <span style={{ minWidth: 0 }}>
              <span className={s.uploadName} style={{ display: 'block' }}>
                {j.name}
              </span>
              <span className={s.uploadState} style={j.state === 'failed' ? { color: 'var(--mx-danger)' } : undefined}>
                {j.state === 'failed' ? j.error : '正在上传并读取文字…'}
              </span>
            </span>
            {j.state === 'uploading' ? (
              <span className={s.uploadRowActions}>
                <IconButton label="取消上传" size="sm" onClick={() => onCancel(j.id)}>
                  <X />
                </IconButton>
              </span>
            ) : (
              <span className={s.uploadRowActions}>
                {j.file && (
                  <IconButton label="重试上传" size="sm" onClick={() => onRetry(j.id)}>
                    <RefreshCw />
                  </IconButton>
                )}
                <IconButton label="移除这条" size="sm" onClick={() => onDismiss(j.id)}>
                  <X />
                </IconButton>
              </span>
            )}
          </span>
        </li>
      ))}
    </ul>
  )
}

function ContentResults({
  query,
  search,
  onOpen,
}: {
  query: string
  search: ReturnType<typeof useContentSearch>
  onOpen: (id: number) => void
}) {
  const q = query.trim()
  if (q.length < 2) {
    return <p className={s.shelfNote}>输入至少两个字，在所有资料的正文里查找。结果按相关程度排列。</p>
  }
  if (search.isLoading) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, padding: '0 4px' }} aria-busy="true">
        {[0, 1, 2].map(i => (
          <Skeleton key={i} height={72} radius={10} />
        ))}
      </div>
    )
  }
  if (search.isError) {
    return (
      <div style={{ padding: '0 8px' }}>
        <Notice tone="warning" title="正文搜索暂时不可用" actions={<Button size="sm" onClick={() => void search.refetch()}>重试</Button>}>
          可以先按标题筛选。
        </Notice>
      </div>
    )
  }
  const hits = search.data ?? []
  if (hits.length === 0) {
    return <Empty icon={<TextSearch />} title="正文里没有找到" body={`没有资料提到「${q}」。换个说法试试。`} />
  }
  return (
    <ul className={s.hits}>
      {hits.map((h, i) => (
        <li key={`${h.material_id}-${i}`}>
          <button type="button" className={s.hit} onClick={() => onOpen(h.material_id)}>
            <span className={s.hitTitle}>
              <TextSearch aria-hidden />
              {displayTitle(h.title || `资料 #${h.material_id}`)}
            </span>
            <p className={s.hitText}>
              {splitHighlight(snippetAround(h.text, q), q).map((part, j) => (part.hit ? <mark key={j}>{part.text}</mark> : <span key={j}>{part.text}</span>))}
            </p>
          </button>
        </li>
      ))}
    </ul>
  )
}

