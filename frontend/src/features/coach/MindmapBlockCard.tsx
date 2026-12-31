import { useEffect, useRef, useState } from 'react'
import {
  Check,
  Copy,
  Download,
  Loader2,
  Maximize2,
  Minimize2,
  Pencil,
  RotateCcw,
  Save,
} from 'lucide-react'
import {
  MindmapCanvas,
  buildMindmapSvgString,
  type MindmapCanvasHandle,
  type MindmapLayoutMode,
  type MindmapNode,
  type MindmapRelation,
} from '../../ui/MindmapCanvas'
import {
  computeMindmapMaxDepth,
  countMindmapNodes,
  normalizeMindmapTree,
  serializeMindmapToMermaid,
} from '../../ui/mindmapTree'
import { MindmapLayoutSwitch } from '../../ui/DiagramControls'
import { toast } from '../../ui/toast'
import { useBlockHeaderDrag } from '../../lib/chatBlockDrag'
import { updateMindmapUiBlock } from '../../services/chatApi'
import { tr } from '../../i18n'
import s from '../../ui/richVisual.module.css'

export interface MindmapBlockPayload {
  kind: 'mindmap'
  block_id: string
  title: string
  root: MindmapNode
  relations: MindmapRelation[]
  mermaid_source: string
  material_id?: number | null
  chapter_id?: number | null
  max_depth?: number
  node_count?: number
}

interface GraphSnapshot {
  root: MindmapNode
  relations: MindmapRelation[]
  mermaidSource: string
}

function isMindmapNode(v: unknown): v is MindmapNode {
  if (!v || typeof v !== 'object') return false
  const rec = v as Record<string, unknown>
  return (
    typeof rec.id === 'string'
    && typeof rec.label === 'string'
    && typeof rec.depth === 'number'
    && Array.isArray(rec.children)
  )
}

function isMindmapBlock(v: unknown): v is MindmapBlockPayload {
  if (!v || typeof v !== 'object') return false
  const rec = v as Record<string, unknown>
  return (
    rec.kind === 'mindmap'
    && typeof rec.block_id === 'string'
    && typeof rec.title === 'string'
    && typeof rec.mermaid_source === 'string'
    && isMindmapNode(rec.root)
  )
}

export function readMindmapBlocks(raw: unknown): MindmapBlockPayload[] {
  if (!Array.isArray(raw)) return []
  return [...new Map(raw.filter(isMindmapBlock).map(item => [item.block_id, item])).values()]
}

function isDarkMode(): boolean {
  if (typeof document === 'undefined') return false
  const root = document.documentElement
  return (
    root.getAttribute('data-mx-theme') === 'dark'
    || root.getAttribute('data-theme') === 'dark'
    || root.classList.contains('dark')
  )
}

export function MindmapBlockCard({
  block,
  resolveImageSrc,
  onOpenMaterial,
  onSaveMindmap,
}: {
  block: MindmapBlockPayload
  resolveImageSrc?: (src: string) => string
  onOpenMaterial?: (materialId: number) => void
  onSaveMindmap?: (nextSource: string) => Promise<void>
}) {
  const [layoutMode, setLayoutMode] = useState<MindmapLayoutMode>('balanced')
  const [collapsedIds, setCollapsedIds] = useState<Set<string>>(() => new Set())
  const [expanded, setExpanded] = useState(false)
  const [editing, setEditing] = useState(false)
  const [current, setCurrent] = useState<GraphSnapshot>(() => ({
    root: normalizeMindmapTree(block.root),
    relations: block.relations || [],
    mermaidSource: block.mermaid_source,
  }))
  const [past, setPast] = useState<GraphSnapshot[]>([])
  const [future, setFuture] = useState<GraphSnapshot[]>([])
  const [savedBaseline, setSavedBaseline] = useState(block.mermaid_source)
  const [savingBlock, setSavingBlock] = useState(false)
  const [copied, setCopied] = useState(false)
  const [savingChapter, setSavingChapter] = useState(false)
  const [savedChapter, setSavedChapter] = useState(false)
  const [dark, setDark] = useState(isDarkMode)
  const canvasRef = useRef<MindmapCanvasHandle | null>(null)
  const copyTimer = useRef<number | null>(null)

  useEffect(() => {
    setCurrent({
      root: normalizeMindmapTree(block.root),
      relations: block.relations || [],
      mermaidSource: block.mermaid_source,
    })
    setSavedBaseline(block.mermaid_source)
    setPast([])
    setFuture([])
    setSavedChapter(false)
  }, [block.block_id, block.mermaid_source, block.relations, block.root])

  useEffect(() => {
    if (typeof MutationObserver === 'undefined' || typeof document === 'undefined') return
    const obs = new MutationObserver(() => setDark(isDarkMode()))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-mx-theme', 'data-theme', 'class'] })
    return () => obs.disconnect()
  }, [])

  useEffect(() => {
    if (!expanded) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !editing) setExpanded(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [expanded, editing])

  useEffect(() => () => {
    if (copyTimer.current) window.clearTimeout(copyTimer.current)
  }, [])

  const isDirty = current.mermaidSource !== savedBaseline

  const handleGraphChange = (nextRoot: MindmapNode, nextRelations: MindmapRelation[]) => {
    const normalized = normalizeMindmapTree(nextRoot)
    const nextSource = serializeMindmapToMermaid(normalized, nextRelations)
    setPast(prev => [...prev.slice(-39), current])
    setFuture([])
    setCurrent({ root: normalized, relations: nextRelations, mermaidSource: nextSource })
    setSavedChapter(false)
  }

  const handleUndo = () => {
    if (past.length === 0) return
    const prevSnap = past[past.length - 1]
    setPast(p => p.slice(0, -1))
    setFuture(f => [current, ...f.slice(0, 39)])
    setCurrent(prevSnap)
  }

  const handleRedo = () => {
    if (future.length === 0) return
    const [nextSnap, ...rest] = future
    setFuture(rest)
    setPast(p => [...p.slice(-39), current])
    setCurrent(nextSnap)
  }

  const saveBlockChanges = async () => {
    if (savingBlock || !isDirty) return
    setSavingBlock(true)
    try {
      await updateMindmapUiBlock(block.block_id, {
        title: current.root.label || block.title,
        root: current.root,
        relations: current.relations,
        mermaid_source: current.mermaidSource,
        node_count: countMindmapNodes(current.root),
        max_depth: computeMindmapMaxDepth(current.root),
      })
      setSavedBaseline(current.mermaidSource)
      setEditing(false)
      toast.success(tr('思维导图修改已保存'))
    } catch {
      toast.error(tr('保存思维导图失败，请稍后重试'))
    } finally {
      setSavingBlock(false)
    }
  }

  const toggleCollapse = (id: string) => {
    setCollapsedIds(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const hasCollapsed = collapsedIds.size > 0
  const toggleAllBranches = () => {
    if (collapsedIds.size > 0) {
      setCollapsedIds(new Set())
    } else {
      setCollapsedIds(new Set(current.root.children.filter(c => c.children.length > 0).map(c => c.id)))
    }
  }

  const copySource = async () => {
    try {
      await navigator.clipboard.writeText(current.mermaidSource)
      setCopied(true)
      if (copyTimer.current) window.clearTimeout(copyTimer.current)
      copyTimer.current = window.setTimeout(() => setCopied(false), 1800)
    } catch {
      toast.error(tr('复制失败，请手动选中复制'))
    }
  }

  const downloadSvg = () => {
    const svg = buildMindmapSvgString(current.root, collapsedIds, dark, layoutMode, current.relations)
    const url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `maieutor-mindmap-${block.block_id.slice(0, 8)}.svg`
    a.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  const saveToChapter = async () => {
    if (!onSaveMindmap || savingChapter) return
    setSavingChapter(true)
    try {
      await onSaveMindmap(current.mermaidSource)
      setSavedChapter(true)
      toast.success('已保存到本章导图')
    } catch {
      toast.error('保存本章导图失败，请稍后重试')
    } finally {
      setSavingChapter(false)
    }
  }

  const drag = useBlockHeaderDrag({
    kind: 'mindmap',
    markdown: `\`\`\`mermaid\n${current.mermaidSource.trim()}\n\`\`\``,
    title: current.root.label || block.title,
  })

  return (
    <>
      {expanded && (
        <div
          className={s.expandedScrim}
          aria-hidden
          onClick={() => setExpanded(false)}
        />
      )}
      <div className={expanded ? `${s.card} ${s.expanded}` : s.card} data-no-recall-hotkeys="" data-mindmap-block="true" data-mx-drag-card="">
      <div className={s.toolbar} {...drag}>
        <div className={s.badgeGroup}>
          <span className={s.badge}>{tr('思维导图')}</span>
          <span className={s.lang}>{current.root.label || block.title}</span>
          {current.relations.length > 0 && (
            <span className={s.lang}>· {current.relations.length} 条关联</span>
          )}
        </div>
        <div className={s.actions}>
          <button
            type="button"
            className={s.toolBtn}
            data-active={editing || undefined}
            onClick={() => setEditing(v => !v)}
            title={editing ? '退出图形编辑' : '在画布上直接增、删、改节点'}
          >
            <Pencil size={12} />
            <span>{editing ? '退出编辑' : '编辑导图'}</span>
          </button>
          {isDirty && (
            <button
              type="button"
              className={s.mindmapSaveBtn}
              onClick={() => void saveBlockChanges()}
              disabled={savingBlock}
              title="保存本次图形化修改"
            >
              {savingBlock ? <Loader2 size={12} className={s.spinner} /> : <Save size={12} />}
              <span>保存修改</span>
            </button>
          )}
          <MindmapLayoutSwitch mode={layoutMode} onChange={setLayoutMode} />
          <button
            type="button"
            className={s.toolBtn}
            onClick={toggleAllBranches}
            title={hasCollapsed ? '展开全部分支' : '折叠一级分支'}
          >
            <span>{hasCollapsed ? '全部展开' : '一键折叠'}</span>
          </button>
          <span className={s.actionSep} aria-hidden />
          <button type="button" className={s.iconBtn} onClick={() => canvasRef.current?.fitView()} aria-label="重置视图" title="重置视图">
            <RotateCcw size={12} />
          </button>
          {onSaveMindmap && (
            <button
              type="button"
              className={s.toolBtn}
              onClick={saveToChapter}
              disabled={savingChapter}
              title="保存为当前章节思维导图"
            >
              {savingChapter ? <Loader2 size={13} className={s.spinner} /> : savedChapter ? <Check size={13} /> : <Save size={13} />}
              <span>{savedChapter ? '已存本章' : '设为本章导图'}</span>
            </button>
          )}
          <span className={s.actionSep} aria-hidden />
          <button type="button" className={s.iconBtn} onClick={downloadSvg} title="下载 SVG" aria-label="下载 SVG">
            <Download size={13} />
          </button>
          <button type="button" className={s.iconBtn} onClick={copySource} title="复制 Mermaid 源码" aria-label="复制 Mermaid 源码">
            {copied ? <Check size={13} /> : <Copy size={13} />}
          </button>
          <button
            type="button"
            className={s.iconBtn}
            onClick={() => setExpanded(v => !v)}
            aria-label={expanded ? '退出全屏' : '全屏查看'}
            title={expanded ? '退出全屏' : '全屏查看'}
          >
            {expanded ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
          </button>
        </div>
      </div>

      <MindmapCanvas
        ref={canvasRef}
        root={current.root}
        relations={current.relations}
        dark={dark}
        mode={layoutMode}
        expanded={expanded}
        collapsedIds={collapsedIds}
        onToggleCollapse={toggleCollapse}
        resolveImageSrc={resolveImageSrc}
        onOpenMaterial={onOpenMaterial}
        editable={editing}
        onRequestEdit={() => setEditing(true)}
        onChangeGraph={handleGraphChange}
        canUndo={past.length > 0}
        canRedo={future.length > 0}
        onUndo={handleUndo}
        onRedo={handleRedo}
      />
      </div>
    </>
  )
}
