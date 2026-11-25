import { useState, type DragEvent } from 'react'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, ArchiveRestore, ChevronDown, ChevronRight, Folder, FolderPlus, MessageSquarePlus, MoreHorizontal, Pencil, Pin, PinOff, Search, Trash2, X } from 'lucide-react'
import { Button, Confirm, Dialog, Input, Menu, toast } from '../../ui'
import {
  createProject,
  batchUpdateProjectMaterials,
  getProject,
  deleteConversation,
  deleteProject,
  listConversations,
  listProjects,
  updateConversation,
  updateProject,
  type ChatProject,
  type Conversation,
} from '../../services/conversationApi'
import { getConversationPath } from '../../services/conversationRoute'
import { qk } from '../queryClient'
import { listMaterials, type MaterialItem } from '../../services/materialApi'
import s from './shell.module.css'

type Scope = 'all' | 'unfiled' | number
type ProjectDraft = {
  id: number | null
  name: string
  description: string
  default_instructions: string
  color: string
  materials: MaterialItem[]
  selectedMaterialIds: number[]
  originalMaterialIds: number[]
  loadingMaterials: boolean
  materialsError: string | null
}
const PROJECT_COLORS = ['#1890ff', '#16a34a', '#e07a3e', '#8b5cf6', '#d9467d', '#64748b']
const PAGE_SIZE = 50

function message(error: unknown): string {
  return error instanceof Error ? error.message : '操作失败，请稍后重试'
}

export function ChatSidebarSection({
  ready, pathname, onGo,
}: {
  ready: boolean
  pathname: string
  onGo: (path: string) => void
}) {
  const qc = useQueryClient()
  const [scope, setScope] = useState<Scope>('all')
  const [archived, setArchived] = useState(false)
  const [showSearch, setShowSearch] = useState(false)
  const [search, setSearch] = useState('')
  const [projectsOpen, setProjectsOpen] = useState(true)
  const [renaming, setRenaming] = useState<{ id: number; title: string } | null>(null)
  const [moving, setMoving] = useState<Conversation | null>(null)
  const [deleting, setDeleting] = useState<Conversation | null>(null)
  const [projectDraft, setProjectDraft] = useState<ProjectDraft | null>(null)
  const [deletingProject, setDeletingProject] = useState<ChatProject | null>(null)
  const [saving, setSaving] = useState(false)
  const [draggingId, setDraggingId] = useState<number | null>(null)
  const [dropTarget, setDropTarget] = useState<Scope | null>(null)

  const projects = useQuery({ queryKey: qk.projects, queryFn: listProjects, enabled: ready, staleTime: 60_000 })
  const conversations = useInfiniteQuery({
    queryKey: ['conversations', 'sidebar', scope, archived, search.trim()],
    queryFn: ({ pageParam }) => listConversations({
      skip: pageParam,
      limit: PAGE_SIZE,
      archived,
      search: search.trim() || undefined,
      project_id: typeof scope === 'number' ? scope : undefined,
      unfiled: scope === 'unfiled',
    }),
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) => lastPage.length === PAGE_SIZE ? pages.length * PAGE_SIZE : undefined,
    enabled: ready,
    staleTime: 20_000,
  })
  const rows = conversations.data?.pages.flat() ?? []
  const activeProjects = (projects.data ?? []).filter(p => !p.is_archived)

  const invalidate = async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ['conversations'] }),
      qc.invalidateQueries({ queryKey: qk.projects }),
    ])
  }

  const modify = async (c: Pick<Conversation, 'id'>, data: Parameters<typeof updateConversation>[1], success: string) => {
    try {
      await updateConversation(c.id, data)
      await invalidate()
      if (data.is_archived === true && pathname === getConversationPath(c.id)) onGo('/')
      toast.success(success)
      return true
    } catch (error) {
      toast.error(message(error))
      return false
    }
  }

  const saveTitle = async () => {
    if (!renaming || saving) return
    const title = renaming.title.trim()
    if (!title) return
    setSaving(true)
    try {
      if (await modify({ id: renaming.id }, { title }, '已重命名')) setRenaming(null)
    } finally {
      setSaving(false)
    }
  }

  const saveProject = async () => {
    if (!projectDraft || saving || !projectDraft.name.trim()) return
    setSaving(true)
    try {
      const data = {
        name: projectDraft.name.trim(),
        description: projectDraft.description.trim(),
        default_instructions: projectDraft.default_instructions.trim(),
        color: projectDraft.color,
      }
      const project = projectDraft.id === null
        ? await createProject(data)
        : await updateProject(projectDraft.id, data)
      const additions = projectDraft.selectedMaterialIds.filter(id => !projectDraft.originalMaterialIds.includes(id))
      const removals = projectDraft.originalMaterialIds.filter(id => !projectDraft.selectedMaterialIds.includes(id))
      if (additions.length || removals.length) {
        try {
          await batchUpdateProjectMaterials(project.id, additions, removals)
        } catch (error) {
          // Project itself was saved. Keep dialog open so material associations
          // can be retried instead of incorrectly claiming complete success.
          setProjectDraft(prev => prev ? { ...prev, id: project.id } : null)
          toast.error('项目基本信息已保存，但资料关联失败：' + message(error))
          return
        }
      }
      await invalidate()
      setProjectDraft(null)
      if (projectDraft.id === null) setScope(project.id)
      toast.success(projectDraft.id === null ? '项目已创建' : '项目已更新')
    } catch (error) {
      toast.error(message(error))
    } finally {
      setSaving(false)
    }
  }

  const openProject = (project?: ChatProject) => {
    const id = project?.id ?? null
    setProjectDraft({
      id, name: project?.name ?? '', description: project?.description ?? '',
      default_instructions: project?.default_instructions ?? '',
      color: project?.color ?? PROJECT_COLORS[0],
      materials: [], selectedMaterialIds: [], originalMaterialIds: [],
      loadingMaterials: true, materialsError: null,
    })
    void Promise.all([listMaterials(500), id !== null ? getProject(id) : Promise.resolve(null)])
      .then(([materials, detail]) => {
        const ids = detail?.material_ids ?? []
        setProjectDraft(prev => prev?.id === id ? {
          ...prev, materials, selectedMaterialIds: [...ids], originalMaterialIds: [...ids], loadingMaterials: false,
        } : prev)
      })
      .catch(error => setProjectDraft(prev => prev?.id === id ? {
        ...prev, loadingMaterials: false, materialsError: message(error),
      } : prev))
  }

  const dropChat = (event: DragEvent, target: Scope) => {
    if (draggingId == null || target === 'all') return
    event.preventDefault()
    setDraggingId(null)
    setDropTarget(null)
    void modify({ id: draggingId }, { project_id: target === 'unfiled' ? null : target },
      target === 'unfiled' ? '已移出项目' : '已移入项目')
  }
  const dropProps = (target: Scope) => ({
    onDragOver: (event: DragEvent) => {
      if (draggingId != null && target !== 'all') {
        event.preventDefault()
        event.dataTransfer.dropEffect = 'move'
        setDropTarget(target)
      }
    },
    onDrop: (event: DragEvent) => dropChat(event, target),
  })

  const newChat = () => {
    onGo('/?project_id=' + (typeof scope === 'number' ? scope : 'none'))
  }

  return (
    <div className={s.chatSection} aria-label="聊天管理">
      <div className={s.chatToolbar}>
        <button type="button" className={s.chatViewButton} data-active={!archived || undefined} onClick={() => setArchived(false)}>对话</button>
        <button type="button" className={s.chatViewButton} data-active={archived || undefined} onClick={() => setArchived(true)}>归档</button>
        <button type="button" className={s.chatToolIcon} title="搜索聊天记录" aria-label="搜索聊天记录" onClick={() => setShowSearch(v => !v)}><Search /></button>
        <button type="button" className={s.chatToolIcon} title="新对话" aria-label="新对话" onClick={newChat}><MessageSquarePlus /></button>
      </div>
      {showSearch && (
        <div className={s.chatSearch}>
          <Input size="sm" autoFocus placeholder="搜索标题或消息…" aria-label="搜索聊天记录内容" value={search} onChange={event => setSearch(event.target.value)} />
          <button type="button" className={s.chatToolIcon} aria-label="清除搜索" onClick={() => setSearch('')}><X /></button>
        </div>
      )}
      <div className={s.chatProjectsHead}>
        <button type="button" className={s.chatProjectsToggle} aria-expanded={projectsOpen} onClick={() => setProjectsOpen(v => !v)}>
          {projectsOpen ? <ChevronDown /> : <ChevronRight />} 项目
        </button>
        <button type="button" className={s.chatToolIcon} aria-label="新建项目" title="新建项目" onClick={() => openProject()}><FolderPlus /></button>
      </div>
      {projectsOpen && (
        <div className={s.chatProjects}>
          <button type="button" className={s.chatProjectButton} data-active={scope === 'all' || undefined} onClick={() => setScope('all')}>
            <span>全部对话</span>
          </button>
          <button type="button" className={s.chatProjectButton}
            data-active={scope === 'unfiled' || undefined} data-drop={dropTarget === 'unfiled' || undefined}
            onClick={() => setScope('unfiled')} {...dropProps('unfiled')}>
            <span>未分类</span>
          </button>
          {activeProjects.map(project => (
            <div className={s.chatProjectRow} key={project.id}
              data-drop={dropTarget === project.id || undefined} {...dropProps(project.id)}>
              <button type="button" className={s.chatProjectButton} data-active={scope === project.id || undefined} title={project.name}
                onClick={() => setScope(project.id)}>
                <Folder aria-hidden style={{ color: project.color }} />
                <span className={s.chatEllipsis}>{project.name}</span>
                <small>{project.conversation_count}</small>
              </button>
              <Menu side="right" align="start" trigger={
                <button type="button" className={s.chatRowMore} aria-label={'管理项目：' + project.name}><MoreHorizontal /></button>
              } items={[
                { key: 'edit', label: '编辑项目', icon: <Pencil />, onSelect: () => openProject(project) },
                { key: 'delete', label: '删除项目（保留对话）', icon: <Trash2 />, tone: 'danger', onSelect: () => setDeletingProject(project) },
              ]} />
            </div>
          ))}
        </div>
      )}
      <div className={s.chatListHead}>
        <span title="可以将聊天拖动到上方项目，也可使用右侧菜单操作">{archived ? '已归档对话' : '最近对话 · 可拖动归类'}</span>
        {scope !== 'all' && <button type="button" onClick={() => setScope('all')} title="清除项目筛选">清除筛选</button>}
      </div>
      <div className={s.chatHistory}>
        {conversations.isPending && ready ? <p className={s.chatEmpty}>正在加载…</p> : conversations.isError ? (
          <button type="button" className={s.chatLoadMore} onClick={() => void conversations.refetch()}>加载失败，点击重试</button>
        ) : rows.length === 0 ? (
          <p className={s.chatEmpty}>{archived ? '暂无归档对话' : search.trim() ? '没有匹配的对话' : '暂无对话'}</p>
        ) : rows.map(c => (
          <div className={s.chatHistoryRow} key={c.id}
            draggable={!archived} data-dragging={draggingId === c.id || undefined}
            onDragStart={event => {
              if (archived) return
              setDraggingId(c.id)
              event.dataTransfer.effectAllowed = 'move'
              event.dataTransfer.setData('text/plain', String(c.id))
            }}
            onDragEnd={() => { setDraggingId(null); setDropTarget(null) }}
            data-active={pathname === getConversationPath(c.id) || undefined}>
            <button type="button" className={s.chatHistoryItem}
              title={c.title + (c.project_id ? ' · ' + (activeProjects.find(p => p.id === c.project_id)?.name ?? '项目') : '')}
              aria-current={pathname === getConversationPath(c.id) ? 'page' : undefined}
              onClick={() => onGo(getConversationPath(c.id))}>
              {c.is_pinned && !archived && <Pin className={s.chatPinned} aria-label="已置顶" />}
              <span className={s.chatEllipsis}>{c.title || '新对话'}</span>
            </button>
            <Menu side="right" align="start" trigger={
              <button type="button" className={s.chatRowMore} aria-label={'管理对话：' + (c.title || '新对话')}><MoreHorizontal /></button>
            } items={[
              { key: 'rename', label: '重命名', icon: <Pencil />, onSelect: () => setRenaming({ id: c.id, title: c.title || '' }) },
              ...(archived ? [] : [
                { key: 'pin', label: c.is_pinned ? '取消置顶' : '置顶', icon: c.is_pinned ? <PinOff /> : <Pin />, onSelect: () => void modify(c, { is_pinned: !c.is_pinned }, c.is_pinned ? '已取消置顶' : '已置顶') },
                { key: 'move', label: '移动到项目 / 分类', icon: <Folder />, onSelect: () => setMoving(c) },
              ]),
              { key: 'archive', label: archived ? '恢复对话' : '归档对话', icon: archived ? <ArchiveRestore /> : <Archive />,
                onSelect: () => void modify(c, { is_archived: !archived }, archived ? '对话已恢复' : '对话已归档') },
              { key: 'separator', type: 'separator' },
              { key: 'delete', label: '永久删除', icon: <Trash2 />, tone: 'danger', onSelect: () => setDeleting(c) },
            ]} />
          </div>
        ))}
        {conversations.hasNextPage && (
          <button type="button" className={s.chatLoadMore} disabled={conversations.isFetchingNextPage} onClick={() => void conversations.fetchNextPage()}>
            {conversations.isFetchingNextPage ? '加载中…' : '加载更多对话'}
          </button>
        )}
      </div>

      <Dialog open={!!renaming} onOpenChange={open => !open && setRenaming(null)} title="重命名对话"
        footer={<><Button variant="secondary" onClick={() => setRenaming(null)}>取消</Button><Button disabled={!renaming?.title.trim() || saving} onClick={() => void saveTitle()}>保存</Button></>}>
        <Input autoFocus maxLength={200} aria-label="新的对话标题" value={renaming?.title ?? ''} onChange={event => setRenaming(prev => prev ? { ...prev, title: event.target.value } : null)}
          onKeyDown={event => { if (event.key === 'Enter') void saveTitle() }} />
      </Dialog>

      <Dialog open={!!moving} onOpenChange={open => !open && setMoving(null)} title="移动到项目"
        description={moving?.title || '为此对话选择项目'}>
        <div className={s.chatMoveOptions}>
          <button type="button" onClick={async () => {
            if (moving && await modify(moving, { project_id: null }, '已移出项目')) setMoving(null)
          }}>未分类（移出项目）</button>
          {activeProjects.map(project => (
            <button key={project.id} type="button" disabled={moving?.project_id === project.id}
              onClick={async () => { if (moving && await modify(moving, { project_id: project.id }, '已移动到项目')) setMoving(null) }}>
              <Folder /> {project.name} {moving?.project_id === project.id ? '（当前）' : ''}
            </button>
          ))}
          {activeProjects.length === 0 && <p className={s.chatEmpty}>还没有项目，请先点击侧边栏「新建项目」。</p>}
        </div>
      </Dialog>

      <Dialog open={!!projectDraft} onOpenChange={open => !open && setProjectDraft(null)}
        title={projectDraft?.id === null ? '新建项目' : '编辑项目'}
        footer={<><Button variant="secondary" onClick={() => setProjectDraft(null)}>取消</Button><Button disabled={!projectDraft?.name.trim() || saving || projectDraft?.loadingMaterials || !!projectDraft?.materialsError} onClick={() => void saveProject()}>{saving ? '保存中…' : '保存'}</Button></>}>
        <div className={s.chatProjectForm}>
          <label>项目名称 <Input maxLength={200} autoFocus placeholder="例如：Agent 学习" value={projectDraft?.name ?? ''}
            onChange={event => setProjectDraft(prev => prev ? { ...prev, name: event.target.value } : null)}
            onKeyDown={event => { if (event.key === 'Enter') void saveProject() }} /></label>
          <label>项目描述（可选） <textarea maxLength={1000} rows={2} placeholder="这个项目主要讨论什么？" value={projectDraft?.description ?? ''}
            onChange={event => setProjectDraft(prev => prev ? { ...prev, description: event.target.value } : null)} /></label>
          <label>项目专属指令（可选） <textarea maxLength={2000} rows={3} placeholder="例如：回答尽量结合本项目资料" value={projectDraft?.default_instructions ?? ''}
            onChange={event => setProjectDraft(prev => prev ? { ...prev, default_instructions: event.target.value } : null)} /></label>
          <div className={s.chatProjectColors} role="group" aria-label="项目颜色">
            <span>项目颜色</span>
            <div>{PROJECT_COLORS.map(color => <button key={color} type="button"
              className={s.chatProjectColor}
              style={{ backgroundColor: color }}
              aria-label={'选择颜色 ' + color} aria-pressed={projectDraft?.color === color}
              onClick={() => setProjectDraft(prev => prev ? { ...prev, color } : null)} />)}</div>
          </div>
          <div className={s.chatProjectMaterialBox} aria-label="项目资料管理">
            <strong>项目资料（可多选）</strong>
            {projectDraft?.loadingMaterials ? <p>正在读取资料…</p> : projectDraft?.materialsError ?
              <p role="alert">读取资料失败：{projectDraft.materialsError}。请关闭后重试。</p> :
              projectDraft?.materials.length ? <div className={s.chatProjectMaterialList}>
                {projectDraft.materials.map(m => <label key={m.id}>
                  <input type="checkbox" checked={projectDraft.selectedMaterialIds.includes(m.id)}
                    onChange={event => setProjectDraft(prev => prev ? {
                      ...prev,
                      selectedMaterialIds: event.target.checked
                        ? [...prev.selectedMaterialIds, m.id]
                        : prev.selectedMaterialIds.filter(id => id !== m.id),
                    } : null)} />
                  <span className={s.chatEllipsis} title={m.title}>{m.title}</span>
                </label>)}
              </div> : <p>暂无资料，可以先到资料库上传。</p>}
            <small>已选择 {projectDraft?.selectedMaterialIds.length ?? 0} 份。资料仍留在原资料库，可同时关联多个项目。</small>
          </div>
          <p className={s.chatProjectHint}>删除项目只解除分类，不会删除项目内的聊天记录。</p>
        </div>
      </Dialog>
      <Confirm open={!!deleting} onOpenChange={v => !v && setDeleting(null)} tone="danger" title="永久删除这段对话？"
        description={'「' + (deleting?.title || '未命名对话') + '」的消息将永久删除，无法通过归档恢复。'}
        confirmLabel="永久删除" onConfirm={async () => {
          if (!deleting) return
          try {
            await deleteConversation(deleting.id)
            await invalidate()
            if (pathname === getConversationPath(deleting.id)) onGo('/')
            toast.success('对话已删除')
            setDeleting(null)
          } catch (error) {
            toast.error(message(error))
            throw error
          }
        }} />
      <Confirm open={!!deletingProject} onOpenChange={v => !v && setDeletingProject(null)} tone="danger" title="删除这个项目？"
        description={'仅删除「' + (deletingProject?.name || '') + '」这个分类。所有聊天记录会保留，自动归入「未分类」。'}
        confirmLabel="删除项目" onConfirm={async () => {
          if (!deletingProject) return
          try {
            await deleteProject(deletingProject.id)
            if (scope === deletingProject.id) setScope('all')
            await invalidate()
            toast.success('项目已删除，聊天记录已保留')
            setDeletingProject(null)
          } catch (error) {
            toast.error(message(error))
            throw error
          }
        }} />
    </div>
  )
}
