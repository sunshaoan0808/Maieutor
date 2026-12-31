import {
  useEffect,
  useMemo,
  useState,
  type CSSProperties,
  type DragEvent,
} from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  Folder,
  FolderOpen,
  MessageCircleQuestion,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  Plus,
  Trash2,
} from 'lucide-react'
import { Skeleton } from '../../ui/controls'
import { Menu } from '../../ui/overlays'
import {
  listConversations,
  type ChatProject,
  type Conversation,
} from '../../services/conversationApi'
import type { SideThreadItem } from '../../services/sideThreadsApi'
import { getConversationPath } from '../../services/conversationRoute'
import { tr, trf, useLocaleStore } from '../../i18n'
import s from './shell.module.css'

const PROJECT_FETCH_LIMIT = 100
const PROJECT_PREVIEW_LIMIT = 8

function useAnimatedPresence(open: boolean, durationMs = 260): boolean {
  const [present, setPresent] = useState(open)
  useEffect(() => {
    if (open) {
      setPresent(true)
      return
    }
    const timer = window.setTimeout(() => setPresent(false), durationMs)
    return () => window.clearTimeout(timer)
  }, [open, durationMs])
  return open || present
}

export interface ConversationRowProps {
  conversation: Conversation
  variant: 'pinned' | 'project' | 'recent' | 'search'
  isActive: boolean
  isDragging: boolean
  parentProject: ChatProject | null
  onOpen: (id: number) => void
  onDragStart: (conversation: Conversation, event: DragEvent) => void
  onDragEnd: () => void
  onRename: (conversation: Conversation) => void
  onTogglePin: (conversation: Conversation) => void
  onMove: (conversation: Conversation) => void
  onDelete: (conversation: Conversation) => void
}

export function ConversationRow({
  conversation: c,
  variant,
  isActive,
  isDragging,
  parentProject,
  onOpen,
  onDragStart,
  onDragEnd,
  onRename,
  onTogglePin,
  onMove,
  onDelete,
}: ConversationRowProps) {
  useLocaleStore(st => st.locale)
  const titleText = c.title || tr('新对话')
  const tooltip =
    titleText + (parentProject && variant !== 'project' ? ' · ' + parentProject.name : '')

  return (
    <div
      className={s.chatHistoryRow}
      draggable
      data-variant={variant}
      data-dragging={isDragging || undefined}
      data-active={isActive || undefined}
      onDragStart={event => onDragStart(c, event)}
      onDragEnd={onDragEnd}
    >
      <button
        type="button"
        className={s.chatHistoryItem}
        title={tooltip}
        aria-current={isActive ? 'page' : undefined}
        onClick={() => onOpen(c.id)}
      >
        {variant === 'project' && c.is_pinned && (
          <Pin className={s.chatInlinePin} aria-label="已置顶" />
        )}
        <span className={s.chatEllipsis}>{titleText}</span>
        {variant === 'search' && parentProject && (
          <span className={s.chatSearchProjectTag}>
            <span
              className={s.chatSearchProjectPip}
              style={{ backgroundColor: parentProject.color }}
              aria-hidden="true"
            />
            <span className={s.chatEllipsis}>{parentProject.name}</span>
          </span>
        )}
      </button>
      <div className={s.chatRowActions}>
        <Menu
          side="right"
          align="start"
          trigger={
            <button type="button" className={s.chatRowMore} aria-label={trf('管理对话：{0}', [titleText])}>
              <MoreHorizontal />
            </button>
          }
          items={[
            { key: 'rename', label: '重命名', icon: <Pencil />, onSelect: () => onRename(c) },
            {
              key: 'pin',
              label: c.is_pinned ? '取消置顶' : '置顶',
              icon: c.is_pinned ? <PinOff /> : <Pin />,
              onSelect: () => onTogglePin(c),
            },
            {
              key: 'move',
              label: '移动到项目 / 分类',
              icon: <Folder />,
              onSelect: () => onMove(c),
            },
            { key: 'sep', type: 'separator' },
            {
              key: 'delete',
              label: '永久删除',
              icon: <Trash2 />,
              tone: 'danger',
              onSelect: () => onDelete(c),
            },
          ]}
        />
      </div>
    </div>
  )
}

interface ProjectConversationTreeProps {
  project: ChatProject
  ready: boolean
  expanded: boolean
  previewRows: Conversation[]
  pathname: string
  draggingId: number | null
  onOpenConversation: (id: number) => void
  onOpenWorkspace: (project: ChatProject) => void
  onDragStart: (conversation: Conversation, event: DragEvent) => void
  onDragEnd: () => void
  onRename: (conversation: Conversation) => void
  onTogglePin: (conversation: Conversation) => void
  onMove: (conversation: Conversation) => void
  onDelete: (conversation: Conversation) => void
  onLayoutChange?: () => void
}

function ProjectConversationTree({
  project,
  ready,
  expanded,
  previewRows,
  pathname,
  draggingId,
  onOpenConversation,
  onOpenWorkspace,
  onDragStart,
  onDragEnd,
  onRename,
  onTogglePin,
  onMove,
  onDelete,
  onLayoutChange,
}: ProjectConversationTreeProps) {
  useLocaleStore(st => st.locale)
  const [showAll, setShowAll] = useState(false)
  const convs = useQuery({
    queryKey: ['conversations', 'sidebar', 'project', project.id],
    queryFn: () => listConversations({ archived: false, project_id: project.id, limit: PROJECT_FETCH_LIMIT }),
    enabled: ready && expanded,
    placeholderData: previewRows.length > 0 ? previewRows : undefined,
    staleTime: 20_000,
  })

  const rows = useMemo(
    () => (convs.data ?? []).filter(c => !c.is_archived && c.project_id === project.id),
    [convs.data, project.id],
  )

  const activeBeyondLimit = useMemo(
    () => rows.some((c, index) => index >= PROJECT_PREVIEW_LIMIT && pathname === getConversationPath(c.id)),
    [rows, pathname],
  )
  const effectiveShowAll = showAll || activeBeyondLimit
  const visibleRows = effectiveShowAll ? rows : rows.slice(0, PROJECT_PREVIEW_LIMIT)
  const hiddenCount = rows.length - visibleRows.length

  useEffect(() => {
    onLayoutChange?.()
  }, [rows.length, effectiveShowAll, convs.isPending, onLayoutChange])

  return (
    <div
      className={s.chatProjectChildren}
      style={{ '--proj-color': project.color } as CSSProperties}
    >
      {convs.isPending && ready && rows.length === 0 && project.conversation_count > 0 ? (
        <div className={s.chatTreeSkeletons} aria-busy="true" aria-label="正在加载项目对话…">
          <Skeleton width="82%" height={20} radius={6} />
          <Skeleton width="66%" height={20} radius={6} />
        </div>
      ) : convs.isError ? (
        <button type="button" className={s.chatTreeMoreBtn} onClick={() => void convs.refetch()}>
          加载失败，点击重试
        </button>
      ) : rows.length === 0 ? (
        <button
          type="button"
          className={s.chatTreeEmptyBtn}
          onClick={() => onOpenWorkspace(project)}
        >
          <Plus aria-hidden="true" />
          <span>在项目中新建对话</span>
        </button>
      ) : (
        <>
          {visibleRows.map(c => (
            <ConversationRow
              key={c.id}
              conversation={c}
              variant="project"
              isActive={pathname === getConversationPath(c.id)}
              isDragging={draggingId === c.id}
              parentProject={project}
              onOpen={onOpenConversation}
              onDragStart={onDragStart}
              onDragEnd={onDragEnd}
              onRename={onRename}
              onTogglePin={onTogglePin}
              onMove={onMove}
              onDelete={onDelete}
            />
          ))}
          {hiddenCount > 0 && (
            <button
              type="button"
              className={s.chatTreeMoreBtn}
              onClick={() => setShowAll(true)}
            >
              {trf('展开其余 {0} 条对话', [hiddenCount])}
            </button>
          )}
          {showAll && rows.length > PROJECT_PREVIEW_LIMIT && !activeBeyondLimit && (
            <button
              type="button"
              className={s.chatTreeMoreBtn}
              onClick={() => setShowAll(false)}
            >
              收起部分对话
            </button>
          )}
        </>
      )}
    </div>
  )
}

export interface ProjectFolderItemProps {
  project: ChatProject
  ready: boolean
  isExpanded: boolean
  isDropTarget: boolean
  previewRows: Conversation[]
  pathname: string
  draggingId: number | null
  dropProps: {
    onDragOver: (event: DragEvent) => void
    onDragLeave: (event: DragEvent) => void
    onDrop: (event: DragEvent) => void
  }
  onToggleExpand: (id: number) => void
  onOpenWorkspace: (project: ChatProject) => void
  onEditProject: (project: ChatProject) => void
  onDeleteProject: (project: ChatProject) => void
  onOpenConversation: (id: number) => void
  onDragStart: (conversation: Conversation, event: DragEvent) => void
  onDragEnd: () => void
  onRename: (conversation: Conversation) => void
  onTogglePin: (conversation: Conversation) => void
  onMove: (conversation: Conversation) => void
  onDelete: (conversation: Conversation) => void
  onLayoutChange?: () => void
}

export function ProjectFolderItem({
  project,
  ready,
  isExpanded,
  isDropTarget,
  previewRows,
  pathname,
  draggingId,
  dropProps,
  onToggleExpand,
  onOpenWorkspace,
  onEditProject,
  onDeleteProject,
  onOpenConversation,
  onDragStart,
  onDragEnd,
  onRename,
  onTogglePin,
  onMove,
  onDelete,
  onLayoutChange,
}: ProjectFolderItemProps) {
  useLocaleStore(st => st.locale)
  const treePresent = useAnimatedPresence(isExpanded, 260)

  return (
    <div
      className={s.chatProjectGroup}
      data-open={isExpanded || undefined}
      data-drop={isDropTarget || undefined}
      style={{ '--proj-color': project.color } as CSSProperties}
      {...dropProps}
    >
      <div
        className={s.chatProjectRow}
        data-open={isExpanded || undefined}
        data-drop={isDropTarget || undefined}
      >
        <button
          type="button"
          className={s.chatProjectButton}
          aria-expanded={isExpanded}
          title={project.name}
          onClick={() => onToggleExpand(project.id)}
        >
          <span className={s.chatProjectIcon} aria-hidden="true">
            {isExpanded ? <FolderOpen /> : <Folder />}
          </span>
          <span className={s.chatEllipsis}>{project.name}</span>
          {project.conversation_count > 0 && (
            <small className={s.chatProjectCount}>{project.conversation_count}</small>
          )}
        </button>
        <div className={s.chatRowActions}>
          <button
            type="button"
            className={s.chatRowActionBtn}
            title={trf('进入项目工作区：{0}', [project.name])}
            aria-label={trf('进入项目工作区：{0}', [project.name])}
            onClick={() => onOpenWorkspace(project)}
          >
            <Plus />
          </button>
          <Menu
            side="right"
            align="start"
            trigger={
              <button type="button" className={s.chatRowMore} aria-label={trf('管理项目：{0}', [project.name])}>
                <MoreHorizontal />
              </button>
            }
            items={[
              { key: 'open', label: '进入项目工作区', icon: <FolderOpen />, onSelect: () => onOpenWorkspace(project) },
              { key: 'edit', label: '编辑项目', icon: <Pencil />, onSelect: () => onEditProject(project) },
              {
                key: 'delete',
                label: '删除项目（保留对话）',
                icon: <Trash2 />,
                tone: 'danger',
                onSelect: () => onDeleteProject(project),
              },
            ]}
          />
        </div>
      </div>

      <div
        className={s.chatTreeCollapse}
        data-open={isExpanded ? 'true' : 'false'}
        aria-hidden={!isExpanded || undefined}
        ref={node => {
          if (node) (node as HTMLElement & { inert: boolean }).inert = !isExpanded
        }}
        onTransitionEnd={() => onLayoutChange?.()}
      >
        <div className={s.chatTreeCollapseInner}>
          {treePresent && (
            <ProjectConversationTree
              project={project}
              ready={ready}
              expanded={isExpanded}
              previewRows={previewRows}
              pathname={pathname}
              draggingId={draggingId}
              onOpenConversation={onOpenConversation}
              onOpenWorkspace={onOpenWorkspace}
              onDragStart={onDragStart}
              onDragEnd={onDragEnd}
              onRename={onRename}
              onTogglePin={onTogglePin}
              onMove={onMove}
              onDelete={onDelete}
              onLayoutChange={onLayoutChange}
            />
          )}
        </div>
      </div>
    </div>
  )
}

export function SideThreadRow({
  thread,
  isActive,
  onOpen,
  onDelete,
}: {
  thread: SideThreadItem
  isActive: boolean
  onOpen: (thread: SideThreadItem) => void
  onDelete: (thread: SideThreadItem) => void
}) {
  useLocaleStore(st => st.locale)
  const titleText = thread.term || tr('临时提问')
  const statusLabel =
    thread.status === 'needs_review'
      ? tr('待巩固')
      : thread.status === 'resolved'
        ? tr('已理清')
        : tr('进行中')
  const tooltip = thread.resolution_summary
    ? `${titleText} · ${thread.resolution_summary}`
    : `${titleText} · ${statusLabel}`

  return (
    <div
      className={s.chatHistoryRow}
      data-variant="side"
      data-side-thread-nav="true"
      data-active={isActive || undefined}
    >
      <button
        type="button"
        className={s.chatHistoryItem}
        title={tooltip}
        aria-current={isActive ? 'true' : undefined}
        onClick={() => onOpen(thread)}
      >
        <MessageCircleQuestion className={s.chatSideIcon} aria-hidden="true" />
        <span className={s.chatEllipsis}>{titleText}</span>
        {(thread.status === 'needs_review' || thread.status === 'resolved') && (
          <span
            className={s.chatSideStatusDot}
            data-status={thread.status}
            aria-label={statusLabel}
          />
        )}
      </button>
      <div className={s.chatRowActions}>
        <Menu
          side="right"
          align="start"
          trigger={
            <button type="button" className={s.chatRowMore} aria-label={trf('管理临时提问：{0}', [titleText])}>
              <MoreHorizontal />
            </button>
          }
          items={[
            { key: 'open', label: '在临时小窗中打开', icon: <MessageCircleQuestion />, onSelect: () => onOpen(thread) },
            { key: 'sep', type: 'separator' },
            {
              key: 'delete',
              label: '删除记录',
              icon: <Trash2 />,
              tone: 'danger',
              onSelect: () => onDelete(thread),
            },
          ]}
        />
      </div>
    </div>
  )
}
