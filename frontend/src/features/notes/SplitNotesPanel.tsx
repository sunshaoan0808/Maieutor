import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent, type ReactNode } from 'react'
import {
  ArrowLeftRight,
  Check,
  ChevronDown,
  ExternalLink,
  FileText,
  Folder,
  Plus,
  Search,
  Sparkles,
  X,
} from 'lucide-react'
import { useAuthStore } from '../../stores/authStore'
import { buildNoteTree, type MaterialTreeNode } from '../materials/folderDrop'
import type { OfflineNoteItem } from '../../hooks/useOfflineNotes'
import { readCustomNoteFolders } from './splitNoteEvents'
import { useNotesEditor } from './useNotesEditor'
import type { useSplitNoteDraft } from './useSplitNoteDraft'
import { uploadImage } from '../../services/imageApi'
import { tr, trf } from '../../i18n'
import {
  clearChatBlockDragState,
  hasChatBlockDragData,
  readChatBlockDragData,
  type ChatDraggableBlock,
} from '../../lib/chatBlockDrag'
import {
  Button,
  IconButton,
  Popover,
  Skeleton,
} from '../../ui'
import {
  MarkdownLiveEditor,
  type MarkdownLiveEditorHandle,
  type MarkdownLiveEditorImageResult,
} from '../../ui/MarkdownLiveEditor'
import s from './splitNotes.module.css'

export interface SplitNotesPanelProps {
  side: 'left' | 'right'
  resizing?: boolean
  defaultNoteTitle?: string | null
  draft: ReturnType<typeof useSplitNoteDraft>
  selectedId: string | null
  onSelect: (id: string | null) => void
  pendingBlock?: ChatDraggableBlock
  onPendingBlockConsumed: () => void
  onToggleSide: () => void
  onOpenFullNotes: (noteId?: string | number | null) => void
  onClose: () => void
  onResizeStart: (event: React.PointerEvent<HTMLDivElement>) => void
  onResizeReset?: () => void
}

export function SplitNotesPanel({
  side,
  resizing = false,
  defaultNoteTitle,
  draft,
  selectedId,
  onSelect,
  pendingBlock,
  onPendingBlockConsumed,
  onToggleSide,
  onOpenFullNotes,
  onClose,
  onResizeStart,
  onResizeReset,
}: SplitNotesPanelProps) {
  const userId = useAuthStore(st => st.user?.id)
  const editor = useNotesEditor({ autoSelect: false })
  const active = selectedId ? editor.active : null
  const title = active ? editor.title : draft.title
  const content = active ? editor.content : draft.content
  const mdEditorRef = useRef<MarkdownLiveEditorHandle | null>(null)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [pickerQuery, setPickerQuery] = useState('')
  const [dragOver, setDragOver] = useState(false)
  const dragDepthRef = useRef(0)
  const consumed = useRef<ChatDraggableBlock | null>(null)

  useEffect(() => {
    if (!editor.loaded || !selectedId || active?._localId === selectedId) return
    const saved = editor.notes.find(note => note._localId === selectedId)
    if (saved) editor.open(saved)
    else onSelect(null)
  }, [active, editor, selectedId, onSelect])

  const insertBlock = (block: ChatDraggableBlock, coords?: { left: number; top: number }) => {
    if (!active && !title.trim() && block.title) draft.update({ title: block.title })
    if (!mdEditorRef.current?.insertMarkdownBlock(block.markdown, coords)) {
      const next = content.trim() ? `${content.trimEnd()}\n\n${block.markdown}\n` : `${block.markdown}\n`
      if (active) editor.setContent(next)
      else draft.update({ content: next })
    }
  }

  useEffect(() => {
    if (!pendingBlock || pendingBlock === consumed.current || (selectedId && !active)) return
    consumed.current = pendingBlock
    insertBlock(pendingBlock)
    onPendingBlockConsumed()
  })

  const uploadForEditor = useCallback(async (file: File): Promise<MarkdownLiveEditorImageResult | null> => {
    const r = await uploadImage(file)
    return r ? { url: r.url, markdown: r.markdown, alt: r.original_name || file.name } : null
  }, [])

  const handleCreateFreshNote = async (targetFolder?: string | null) => {
    const resolvedFolder = targetFolder !== undefined ? targetFolder : (active?.folder_path ?? null)
    const created = await editor.createNote({
      title: (defaultNoteTitle || tr('新笔记')).slice(0, 120),
      content: '',
      note_type: 'general',
      folder_path: resolvedFolder?.trim() || null,
      tags: [],
    })
    editor.openCreated(created)
    onSelect(created._localId)
    setPickerOpen(false)
    window.setTimeout(() => mdEditorRef.current?.focus(), 60)
  }

  const handlePanelDragEnter = (e: DragEvent<HTMLElement>) => {
    if (!hasChatBlockDragData(e.dataTransfer)) return
    dragDepthRef.current += 1
    setDragOver(true)
  }

  const handlePanelDragOver = (e: DragEvent<HTMLElement>) => {
    if (!hasChatBlockDragData(e.dataTransfer)) return
    e.preventDefault()
    e.dataTransfer.dropEffect = 'copy'
    if (!dragOver) setDragOver(true)
  }

  const handlePanelDragLeave = () => {
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1)
    if (dragDepthRef.current === 0) setDragOver(false)
  }

  const handlePanelDrop = (e: DragEvent<HTMLElement>) => {
    dragDepthRef.current = 0
    setDragOver(false)
    if (e.defaultPrevented) return
    const block = readChatBlockDragData(e.dataTransfer)
    if (!block) return
    e.preventDefault()
    e.stopPropagation()
    clearChatBlockDragState()
    insertBlock(block, { left: e.clientX, top: e.clientY })
  }

  const filteredNotes = useMemo(() => {
    const q = pickerQuery.trim().toLowerCase()
    if (!q) return editor.notes.slice(0, 80)
    return editor.notes
      .filter(n => `${n.title}\n${n.folder_path ?? ''}\n${(n.tags ?? []).join(' ')}`.toLowerCase().includes(q))
      .slice(0, 80)
  }, [editor.notes, pickerQuery])

  const noteTree = useMemo(() => {
    const customFolders = pickerQuery.trim() ? [] : readCustomNoteFolders(userId)
    return buildNoteTree(filteredNotes, customFolders)
  }, [filteredNotes, pickerQuery, userId])

  const renderFolderGroup = (node: MaterialTreeNode<OfflineNoteItem>): ReactNode => (
    <div key={node.path}>
      <div className={s.pickerGroupHead}>
        <span className={s.pickerGroupLabel} title={node.path}>
          <Folder size={12} aria-hidden />
          <span>{node.path}</span>
        </span>
        <button
          type="button"
          className={s.pickerGroupAdd}
          aria-label={trf('在「{0}」下新建笔记', [node.name])}
          title={trf('在「{0}」下新建笔记', [node.name])}
          onClick={() => void handleCreateFreshNote(node.path)}
        >
          <Plus size={12} aria-hidden />
        </button>
      </div>
      {node.files.map(n => {
        const selected = selectedId === n._localId
        return (
          <button
            key={n._localId}
            type="button"
            className={`${s.pickerItem} ${s.pickerItemNested}`}
            data-active={selected ? 'true' : undefined}
            onClick={() => {
              editor.open(n)
              onSelect(n._localId)
              setPickerOpen(false)
            }}
          >
            <span className={s.pickerItemTitle}>{n.title || tr('无标题笔记')}</span>
            {selected && <Check size={13} aria-hidden />}
          </button>
        )
      })}
      {node.children.map(child => renderFolderGroup(child))}
    </div>
  )

  const statusText =
    editor.status === 'saving'
      ? tr('保存中…')
      : editor.status === 'error'
        ? tr('保存失败')
        : editor.status === 'dirty'
          ? tr('待保存')
          : tr('已自动保存')

  return (
    <aside
      className={s.panel}
      data-side={side}
      data-resizing={resizing ? 'true' : undefined}
      data-drop-active={dragOver ? 'true' : undefined}
      aria-label={tr('分栏笔记工作区')}
      onDragEnter={handlePanelDragEnter}
      onDragOver={handlePanelDragOver}
      onDragLeave={handlePanelDragLeave}
      onDropCapture={handlePanelDrop}
      onKeyDownCapture={e => {
        if (!active && e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
          e.preventDefault()
          void draft.save()
        }
      }}
    >
      <div
        className={s.resizeHandle}
        data-side={side}
        data-resizing={resizing ? 'true' : undefined}
        role="separator"
        aria-orientation="vertical"
        aria-label={tr('拖动调整笔记栏宽度')}
        title={tr('拖动调整宽度，双击复位 44%')}
        onPointerDown={onResizeStart}
        onDoubleClick={onResizeReset}
      />

      <header className={s.header}>
        <div className={s.headerLeft}>
          <Popover
            open={pickerOpen}
            onOpenChange={setPickerOpen}
            align="start"
            trigger={
              <button type="button" className={s.pickerBtn} title={tr('切换或搜索笔记')}>
                <FileText size={14} aria-hidden />
                <span className={s.pickerLabel}>
                  {active ? (editor.title || tr('无标题笔记')) : tr('本机草稿')}
                </span>
                <ChevronDown size={13} aria-hidden />
              </button>
            }
          >
            <div className={s.pickerPop}>
              <div className={s.pickerSearchRow}>
                <Search size={13} aria-hidden />
                <input
                  type="text"
                  className={s.pickerSearch}
                  placeholder={tr('搜索笔记标题或标签…')}
                  value={pickerQuery}
                  onChange={e => setPickerQuery(e.target.value)}
                />
              </div>
              <div className={s.pickerList}>
                {!pickerQuery.trim() && (
                  <button type="button" className={s.pickerItem} data-active={!active || undefined}
                    onClick={() => {
                      editor.open(null)
                      onSelect(null)
                      setPickerOpen(false)
                    }}>
                    {tr('本机草稿')}
                    {!active && <Check size={13} aria-hidden />}
                  </button>
                )}
                {filteredNotes.length === 0 && noteTree.folders.length === 0 && pickerQuery.trim() ? (
                  <p className={s.pickerEmpty}>{tr('没有找到匹配的笔记')}</p>
                ) : (
                  <>
                    {noteTree.folders.map(folder => renderFolderGroup(folder))}
                    {noteTree.folders.length > 0 && noteTree.files.length > 0 && (
                      <div className={s.pickerGroupHead}>
                        <span className={s.pickerGroupLabel}>{tr('未分文件夹')}</span>
                        <button
                          type="button"
                          className={s.pickerGroupAdd}
                          aria-label={tr('在根目录新建笔记')}
                          title={tr('在根目录新建笔记')}
                          onClick={() => void handleCreateFreshNote(null)}
                        >
                          <Plus size={12} aria-hidden />
                        </button>
                      </div>
                    )}
                    {noteTree.files.map(n => {
                      const selected = selectedId === n._localId
                      return (
                        <button
                          key={n._localId}
                          type="button"
                          className={s.pickerItem}
                          data-active={selected ? 'true' : undefined}
                          onClick={() => {
                            editor.open(n)
                            onSelect(n._localId)
                            setPickerOpen(false)
                          }}
                        >
                          <span className={s.pickerItemTitle}>{n.title || tr('无标题笔记')}</span>
                          {selected && <Check size={13} aria-hidden />}
                        </button>
                      )
                    })}
                  </>
                )}
              </div>
            </div>
          </Popover>
        </div>

        <div className={s.headerActions}>
          <IconButton label={tr('新建笔记')} size="sm" onClick={() => void handleCreateFreshNote()}>
            <Plus />
          </IconButton>
          <IconButton
            label={side === 'right' ? tr('切换到左侧笔记栏') : tr('切换到右侧笔记栏')}
            size="sm"
            onClick={onToggleSide}
          >
            <ArrowLeftRight />
          </IconButton>
          <IconButton
            label={tr('在完整笔记页打开')}
            size="sm"
            onClick={() => onOpenFullNotes(active?._serverId ?? active?._localId ?? null)}
          >
            <ExternalLink />
          </IconButton>
          <IconButton label={tr('收起分栏笔记')} size="sm" className={s.mobileCloseBtn} onClick={onClose}>
            <X />
          </IconButton>
        </div>
      </header>

      {dragOver && (
        <div className={s.dropBanner} role="status">
          <Sparkles size={14} aria-hidden />
          <span>{tr('松开添加到笔记')}</span>
        </div>
      )}

      {selectedId && !active ? <Skeleton height={100} /> : (
        <div className={s.editorBody}>
          <div className={s.metaRow}>
            <input
              type="text"
              className={s.titleInput}
              placeholder={tr('输入笔记标题…')}
              aria-label={tr('笔记标题')}
              value={title}
              onChange={e => active ? editor.setTitle(e.target.value) : draft.update({ title: e.target.value })}
            />
            <span className={s.statusPill} data-status={active ? editor.status : undefined}>
              {active ? statusText : ''}
            </span>
          </div>

          <div className={`${s.mdHost} mx-md`}>
            <MarkdownLiveEditor
              key={active?._localId ?? 'draft'}
              ref={mdEditorRef}
              value={content}
              onChange={value => active ? editor.setContent(value) : draft.update({ content: value })}
              onUploadImage={uploadForEditor}
              placeholder={tr('直接写笔记，或从标题栏拖入图表和表格…')}
              height="100%"
            />
          </div>
          {!active && (
            <footer className={s.draftActions}>
              <Button size="sm" variant="ghost" disabled={!draft.hasNoteDraft || !!draft.savingNoteTarget}
                loading={draft.savingNoteTarget === 'material'} onClick={() => void draft.save('material')}>
                {tr('存为资料')}
              </Button>
              <Button size="sm" variant="primary" disabled={!draft.hasNoteDraft || !!draft.savingNoteTarget}
                loading={draft.savingNoteTarget === 'note'} onClick={() => void draft.save()}>
                {tr('保存到笔记')}
              </Button>
            </footer>
          )}
        </div>
      )}
    </aside>
  )
}
