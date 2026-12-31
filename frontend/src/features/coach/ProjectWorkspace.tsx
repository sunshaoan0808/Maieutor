import { useMemo, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BookOpen,
  FileText,
  Folder,
  Library,
  MessageSquare,
  Pin,
  Plus,
  Search,
  Settings2,
  Trash2,
  Upload,
} from 'lucide-react'
import { Button, Input, Skeleton, toast } from '../../ui'
import {
  addProjectMaterial,
  batchUpdateProjectMaterials,
  getProject,
  listConversations,
  removeProjectMaterial,
  type ChatProject,
} from '../../services/conversationApi'
import { listMaterials } from '../../services/materialApi'
import { extractDroppedFilesWithMeta, MAX_DROPPED_FILES, type CollectedUploadFile } from '../materials/folderDrop'
import { uploadCollectedToLibrary } from '../materials/projectUploadHelper'
import { qk } from '../../app/queryClient'
import { formatMonthDay } from '../../lib/dates'
import s from './projectWorkspace.module.css'

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : '操作失败，请稍后重试'
}

export function ProjectWorkspace({
  project,
  composer,
  onOpenConversation,
  onEditProject,
  onOpenReader,
  onExitProject,
}: {
  project: ChatProject
  composer: ReactNode
  onOpenConversation: (conversationId: number) => void
  onEditProject: () => void
  onOpenReader: (materialId: number) => void
  onExitProject: () => void
}) {
  const qc = useQueryClient()
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const [tab, setTab] = useState<'chats' | 'sources'>('chats')
  const [pickerOpen, setPickerOpen] = useState(false)
  const [librarySearch, setLibrarySearch] = useState('')
  const [uploading, setUploading] = useState(false)
  const [draggingFile, setDraggingFile] = useState(false)
  const [busyId, setBusyId] = useState<number | null>(null)

  const detail = useQuery({
    queryKey: ['project-detail', project.id],
    queryFn: () => getProject(project.id),
    staleTime: 20_000,
  })
  const convs = useQuery({
    queryKey: ['conversations', 'project-workspace', project.id],
    queryFn: () => listConversations({ project_id: project.id, limit: 100 }),
    staleTime: 20_000,
  })
  const materialsQuery = useQuery({
    queryKey: qk.materials,
    queryFn: () => listMaterials(500),
    staleTime: 30_000,
  })

  const activeProject = detail.data ?? project
  const materialIds = activeProject.material_ids ?? []
  const allMaterials = materialsQuery.data ?? []

  const attachedMaterials = useMemo(() => {
    const byId = new Map(allMaterials.map(m => [m.id, m]))
    return materialIds.map(id => byId.get(id)).filter((m): m is (typeof allMaterials)[number] => Boolean(m))
  }, [allMaterials, materialIds])

  const unattachedMaterials = useMemo(() => {
    const attached = new Set(materialIds)
    const q = librarySearch.trim().toLowerCase()
    return allMaterials.filter(m => {
      if (attached.has(m.id)) return false
      if (!q) return true
      return m.title.toLowerCase().includes(q) || (m.file_type ?? '').toLowerCase().includes(q)
    })
  }, [allMaterials, materialIds, librarySearch])

  const invalidateProjectSources = async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ['project-detail', project.id] }),
      qc.invalidateQueries({ queryKey: qk.projects }),
      qc.invalidateQueries({ queryKey: qk.materials }),
    ])
  }

  const handleUploadFiles = async (
    files: FileList | Array<File | CollectedUploadFile>,
    truncatedCount = 0,
  ) => {
    const list = Array.from(files)
    if (!list.length || uploading) return
    setUploading(true)
    try {
      const { uploaded, failed, skipped } = await uploadCollectedToLibrary(list, errorMessage)
      const uploadedIds: number[] = []
      for (const item of uploaded) {
        try {
          await addProjectMaterial(project.id, item.id)
          uploadedIds.push(item.id)
        } catch (error) {
          toast.error(`关联「${item.title}」失败：${errorMessage(error)}`)
        }
      }
      for (const item of failed.slice(0, 3)) {
        toast.error(`上传「${item.name}」失败：${item.error}`)
      }
      if (failed.length > 3) {
        toast.warning(`另有 ${failed.length - 3} 个文件上传失败`)
      }
      if (truncatedCount > 0) {
        toast.warning(`单次最多拖入 ${MAX_DROPPED_FILES} 个文件，另有 ${truncatedCount} 个未导入`)
      } else if (skipped > 0 && uploadedIds.length === 0 && failed.length === 0) {
        toast.warning('所选文件格式不受支持或为空文件')
      }
      if (uploadedIds.length > 0) {
        await invalidateProjectSources()
        toast.success(
          uploadedIds.length === 1 ? '已上传资料并关联到本项目' : `已上传并关联 ${uploadedIds.length} 份资料`,
        )
      }
    } finally {
      setUploading(false)
    }
  }

  const attachFromLibrary = async (materialId: number) => {
    setBusyId(materialId)
    try {
      await batchUpdateProjectMaterials(project.id, [materialId], [])
      await invalidateProjectSources()
      toast.success('已关联到本项目')
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setBusyId(null)
    }
  }

  const detachMaterial = async (materialId: number) => {
    setBusyId(materialId)
    try {
      await removeProjectMaterial(project.id, materialId)
      await invalidateProjectSources()
      toast.success('已从项目移除关联（资料保留在资料库）')
    } catch (error) {
      toast.error(errorMessage(error))
    } finally {
      setBusyId(null)
    }
  }

  const onDropFiles = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.stopPropagation()
    setDraggingFile(false)
    void extractDroppedFilesWithMeta(event.dataTransfer).then(({ files, truncatedCount }) => {
      if (files.length > 0) void handleUploadFiles(files, truncatedCount)
    })
  }

  const rows = convs.data ?? []

  return (
    <div className={s.workspace} aria-label={`项目工作区：${activeProject.name}`}>
      <header className={s.wsHeader}>
        <div className={s.wsTitleWrap}>
          <span className={s.wsFolder} aria-hidden="true">
            <Folder size={20} style={{ color: activeProject.color || 'var(--mx-ink)' }} />
          </span>
          <div className={s.wsTitleText}>
            <h1 className={s.wsTitle}>{activeProject.name}</h1>
            {activeProject.description && <p className={s.wsDesc}>{activeProject.description}</p>}
          </div>
        </div>
        <div className={s.wsActions}>
          <Button size="sm" variant="secondary" icon={<Settings2 size={14} />} onClick={onEditProject}>
            项目设置
          </Button>
          <Button size="sm" variant="ghost" onClick={onExitProject}>
            返回全部对话
          </Button>
        </div>
      </header>

      <div className={s.wsComposerSlot}>{composer}</div>

      <div className={s.wsTabs} role="tablist" aria-label="项目内容视图">
        <div className={s.wsTabGroup}>
          <button
            type="button"
            role="tab"
            className={s.wsTab}
            aria-selected={tab === 'chats'}
            data-active={tab === 'chats' || undefined}
            onClick={() => setTab('chats')}
          >
            <MessageSquare size={14} aria-hidden="true" />
            <span>聊天</span>
            {rows.length > 0 && <span className={s.wsTabCount}>{rows.length}</span>}
          </button>
          <button
            type="button"
            role="tab"
            className={s.wsTab}
            aria-selected={tab === 'sources'}
            data-active={tab === 'sources' || undefined}
            onClick={() => setTab('sources')}
          >
            <Library size={14} aria-hidden="true" />
            <span>来源</span>
            {attachedMaterials.length > 0 && <span className={s.wsTabCount}>{attachedMaterials.length}</span>}
          </button>
        </div>
      </div>

      {tab === 'chats' ? (
        convs.isLoading ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <Skeleton height={44} radius={10} />
            <Skeleton height={44} radius={10} />
          </div>
        ) : rows.length === 0 ? (
          <div className={s.wsEmpty}>
            <strong>暂无聊天</strong>
            <p>「{activeProject.name}」的聊天将显示在此处</p>
          </div>
        ) : (
          <div className={s.wsChatList}>
            {rows.map(c => (
              <button
                key={c.id}
                type="button"
                className={s.wsChatItem}
                onClick={() => onOpenConversation(c.id)}
              >
                <span className={s.wsChatTitle}>
                  {c.is_pinned && <Pin size={13} aria-hidden="true" />}
                  <span>{c.title || '新对话'}</span>
                </span>
                <span className={s.wsChatTime}>
                  {c.updated_at ? formatMonthDay(c.updated_at.slice(0, 10)) : ''}
                </span>
              </button>
            ))}
          </div>
        )
      ) : (
        <div className={s.wsSources}>
          <div
            className={s.dropzone}
            role="button"
            tabIndex={0}
            aria-label="拖入文件或点击上传到本项目来源"
            data-dragging={draggingFile || undefined}
            onClick={() => fileInputRef.current?.click()}
            onKeyDown={e => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                fileInputRef.current?.click()
              }
            }}
            onDragOver={e => {
              e.preventDefault()
              e.dataTransfer.dropEffect = 'copy'
              setDraggingFile(true)
            }}
            onDragLeave={() => setDraggingFile(false)}
            onDrop={onDropFiles}
          >
            <Upload size={16} className={s.dropzoneIcon} aria-hidden="true" />
            <span className={s.dropzoneTitle}>
              {uploading ? '正在上传并关联资料…' : '拖拽资料到此处，或点击上传到本项目'}
            </span>
            <span className={s.dropzoneSub}>上传后会自动加入资料库并作为本项目对话的参考来源</span>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              className={s.hiddenInput}
              accept=".pdf,.md,.markdown,.txt,.docx,.pptx,.epub,.html,.htm,.csv,.json,.png,.jpg,.jpeg,.gif,.webp,.svg"
              onChange={e => {
                if (e.target.files?.length) void handleUploadFiles(e.target.files)
                e.target.value = ''
              }}
            />
          </div>

          <div className={s.wsSourceActions}>
            <span className={s.muted}>
              已关联 {attachedMaterials.length} 份资料（对话时教练会优先结合本项目资料回答）
            </span>
            <Button
              size="sm"
              variant="secondary"
              icon={<Plus size={14} />}
              onClick={() => setPickerOpen(v => !v)}
            >
              {pickerOpen ? '收起资料库' : '从资料库选择'}
            </Button>
          </div>

          {pickerOpen && (
            <div className={s.wsLibraryPicker} aria-label="从资料库关联资料">
              <div className={s.wsLibraryPickerHead}>
                <strong>资料库中的其他资料</strong>
                <span className={s.muted}>{unattachedMaterials.length} 份可选</span>
              </div>
              <Input
                size="sm"
                prefix={<Search size={13} />}
                placeholder="搜索资料标题…"
                aria-label="搜索待关联资料"
                value={librarySearch}
                onChange={e => setLibrarySearch(e.target.value)}
              />
              {unattachedMaterials.length === 0 ? (
                <p className={s.muted}>
                  {allMaterials.length === 0
                    ? '资料库目前为空，可直接拖拽文件到上方上传。'
                    : librarySearch.trim()
                      ? '没有匹配的资料。'
                      : '资料库里的资料都已关联到本项目。'}
                </p>
              ) : (
                <div className={s.materialList}>
                  {unattachedMaterials.map(m => (
                    <div key={m.id} className={s.wsSourceRow}>
                      <span className={s.wsSourceInfo}>
                        <FileText size={14} aria-hidden="true" />
                        <span className={s.wsSourceName} title={m.title}>
                          {m.title}
                        </span>
                        {m.file_type && <span className={s.materialType}>{m.file_type}</span>}
                      </span>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={busyId === m.id}
                        onClick={() => void attachFromLibrary(m.id)}
                      >
                        关联
                      </Button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {attachedMaterials.length > 0 ? (
            <div className={s.wsSourceCard}>
              {attachedMaterials.map(m => (
                <div key={m.id} className={s.wsSourceRow}>
                  <span className={s.wsSourceInfo}>
                    <FileText size={15} aria-hidden="true" />
                    <span className={s.wsSourceName} title={m.title}>
                      {m.title}
                    </span>
                    {m.file_type && <span className={s.materialType}>{m.file_type}</span>}
                  </span>
                  <span className={s.wsSourceRowActions}>
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<BookOpen size={13} />}
                      onClick={() => onOpenReader(m.id)}
                    >
                      精读
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<Trash2 size={13} />}
                      disabled={busyId === m.id}
                      aria-label={'移除关联 ' + m.title}
                      onClick={() => void detachMaterial(m.id)}
                    >
                      移除
                    </Button>
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div className={s.wsEmpty}>
              <strong>还没有关联资料</strong>
              <p>从上方拖拽上传，或点击「从资料库选择」把已有资料关联到本项目。</p>
            </div>
          )}

          <div className={s.wsInstructions}>
            <div className={s.wsInstructionsHead}>
              <span>项目专属指令</span>
              <Button size="sm" variant="ghost" onClick={onEditProject}>
                {activeProject.default_instructions ? '编辑' : '添加指令'}
              </Button>
            </div>
            <p>
              {activeProject.default_instructions ||
                '尚未设置专属指令。你可以在项目设置中约定回答风格或要求结合本项目资料。'}
            </p>
          </div>
        </div>
      )}
    </div>
  )
}
