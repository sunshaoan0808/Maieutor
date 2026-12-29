import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft,
  BookmarkPlus,
  Check,
  ChevronDown,
  GitBranch,
  Loader2,
  PanelLeftOpen,
  Pencil,
  RefreshCw,
  Save,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-react'
import { qk } from '../../app/queryClient'
import { tr, trf } from '../../i18n'
import { ApiRequestError, getApiErrorMessage } from '../../services/apiClient'
import { getNote } from '../../services/noteApi'
import { adoptServerNote } from '../../sync/adoptServerNote'
import { syncEngine } from '../../sync/SyncEngine'
import {
  exportFolderMindmapToNote,
  getFolderMindmap,
  reorganizeFolderMindmap,
  updateFolderMindmap,
  updateMaterialDocRole,
  type FolderMindmapFileItem,
  type FolderMindmapResponse,
  type MaterialDocRole,
} from '../../services/materialApi'
import { Button, Confirm, IconButton, Menu, Notice, Popover, Segmented, Skeleton, toast } from '../../ui'
import { parseMermaidMindmap } from '../../ui/MindmapCanvas'
import { RichVisualBlock } from '../../ui/RichVisualBlock'
import {
  getExamPatternMap,
  type ExamPatternGroup,
  type ExamPatternMapResponse,
} from '../../services/questionDistillationApi'
import { ExamPatternMapPanel } from './ExamPatternMapPanel'
import { FOLDER_SEP } from './folderDrop'
import { FolderDistillationBar } from './DistillationProgressBar'
import { DOC_ROLE_OPTIONS, docRoleLabel, normalizeDocRole } from './materialModel'
import s from './materials.module.css'

export interface FolderMindmapViewProps {
  folderPath: string
  onBack: () => void
  onOpenMaterial?: (materialId: number) => void
  onExpandShelf?: () => void
}

export const folderMindmapQueryKey = (folderPath: string) =>
  ['materials', 'folder-mindmap', folderPath] as const

function reorganizationNotice(status: FolderMindmapResponse['reorganization_status']) {
  switch (status) {
    case 'custom_preserved': return tr('已保留手动编辑的导图。若要重组，请先导出备份，再刷新合并。')
    case 'changed': return tr('重组期间资料或导图已更新，本次结果未覆盖新版本。')
    case 'no_content': return tr('纳入的资料没有可用正文或章节，请先提取文字或调整纳入范围。')
    case 'unavailable': return tr('当前没有可用的 AI 模型，已保留原导图。请检查 AI 设置。')
    case 'timeout': return tr('等待模型响应超时，已保留原导图。请稍后重试。')
    case 'invalid': return tr('模型未返回有效的知识分支，已保留原导图。')
    case 'failed': return tr('AI 服务请求失败，已保留原导图。请稍后重试。')
    default: return tr('本次未完成重组，已保留原导图。')
  }
}

function hasBranches(source: string, nested = false) {
  if (!/^\s*mindmap\s*\n/i.test(source)) return false
  return !!parseMermaidMindmap(source)?.children.some(node =>
    !['暂无纳入导图的资料', '待拆解章节'].includes(node.label) && (!nested || node.children.length > 0),
  )
}

export function FolderMindmapView({
  folderPath,
  onBack,
  onOpenMaterial,
  onExpandShelf,
}: FolderMindmapViewProps) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [scopeOpen, setScopeOpen] = useState(false)
  const [editBase, setEditBase] = useState<FolderMindmapResponse | null>(null)
  const editing = editBase !== null
  const [editSubMode, setEditSubMode] = useState<'visual' | 'code'>('visual')
  const [draftSource, setDraftSource] = useState('')
  const [busy, setBusy] = useState<'scope' | 'refresh' | 'ai' | 'save' | 'export' | null>(null)
  const [roleUpdatingId, setRoleUpdatingId] = useState<number | null>(null)
  const [aiNotice, setAiNotice] = useState<string | null>(null)
  const [pendingMerge, setPendingMerge] = useState<{ base: FolderMindmapResponse; file?: FolderMindmapFileItem } | null>(null)
  const [viewMode, setViewMode] = useState<'mindmap' | 'patterns'>('mindmap')
  const activeFolder = useRef(folderPath)

  const queryKey = folderMindmapQueryKey(folderPath)
  const query = useQuery<FolderMindmapResponse>({
    queryKey,
    queryFn: () => getFolderMindmap(folderPath),
    staleTime: 15_000,
  })
  const patternMapQuery = useQuery<ExamPatternMapResponse | null>({
    queryKey: qk.examPatternMap({ folderPath }),
    enabled: Boolean(folderPath) && typeof getExamPatternMap === 'function',
    retry: false,
    staleTime: 30_000,
    queryFn: async () => {
      if (typeof getExamPatternMap !== 'function') return null
      try {
        return await getExamPatternMap({ folderPath, quiet: true })
      } catch {
        return null
      }
    },
  })

  const data = query.data
  const patternMap = patternMapQuery.data ?? null
  const showPatternTab = Boolean(
    patternMap && (patternMap.total_exam_materials >= 2 || patternMap.patterns.length > 0),
  )
  const isDatedExam = Boolean(
    patternMap && (patternMap.has_year_dimension ?? ((patternMap.comparable_years?.length ?? 0) > 0)),
  )
  const activeView: 'mindmap' | 'patterns' = showPatternTab ? viewMode : 'mindmap'
  const custom = !!data?.is_custom_edited || data?.source_kind === 'custom'
  const savedAI = !custom && (data?.source_kind === 'ai' || (!data?.source_kind && data?.reorganized_by_ai === true))
  const locked = busy !== null || roleUpdatingId != null
  const hasMap = !!data && hasBranches(data.mindmap_source)
  const distilledOriginLabel = !custom && !savedAI && hasMap
    ? data?.mindmap_origin === 'distillation'
      ? tr('基于蒸馏底座')
      : data?.mindmap_origin === 'hybrid'
        ? tr('蒸馏 + 目录骨架')
        : null
    : null
  const editConflict = editing && (data?.mindmap_source !== editBase?.mindmap_source
    || data?.revision !== editBase?.revision || data?.updated_at !== editBase?.updated_at)

  useEffect(() => {
    activeFolder.current = folderPath
    setEditBase(null)
    setAiNotice(null)
    setScopeOpen(false)
    setPendingMerge(null)
    setViewMode('mindmap')
  }, [folderPath])

  const handlePracticePattern = (
    pattern: ExamPatternGroup,
    options?: { originalsOnly?: boolean; interleave?: boolean },
  ) => {
    const prompt = options?.originalsOnly
      ? trf('围绕「{0}」只出 1 道原题练习', [pattern.capability_tag])
      : options?.interleave
        ? trf('围绕「{0}」混排 2 道易混对比题', [pattern.capability_tag])
        : trf('围绕「{0}」出 1 道针对性练习题', [pattern.capability_tag])
    navigate(`/?ask=${encodeURIComponent(prompt)}`)
  }

  const folderLeaf = folderPath.split(FOLDER_SEP).filter(Boolean).pop() || folderPath
  const folderTitle = data?.folder_name || folderLeaf

  const handleToggleFile = async (target: FolderMindmapFileItem) => {
    if (!data || locked || editing) return
    setBusy('scope')
    setAiNotice(null)
    try {
      const nextIncluded = !target.included
      const includedIds: number[] = []
      const excludedIds: number[] = []
      for (const f of data.files) {
        const inc = f.id === target.id ? nextIncluded : f.included
        if (inc) includedIds.push(f.id)
        else excludedIds.push(f.id)
      }
      const request = {
        folder_path: folderPath,
        included_material_ids: includedIds,
        excluded_material_ids: excludedIds,
        expected_updated_at: data.revision ?? data.updated_at ?? undefined,
      }
      const updated = await updateFolderMindmap(request)
      qc.setQueryData(queryKey, updated)
    } catch (err) {
      if (err instanceof ApiRequestError && err.status === 409) void query.refetch()
      toast.error(getApiErrorMessage(err, tr('更新纳入范围失败，请稍后重试')))
    } finally {
      setBusy(null)
    }
  }

  const handleChangeFileRole = async (file: FolderMindmapFileItem, nextRole: MaterialDocRole) => {
    if (locked || editing || normalizeDocRole(file.doc_role) === nextRole) return
    setAiNotice(null)
    setRoleUpdatingId(file.id)
    try {
      await updateMaterialDocRole(file.id, nextRole)
      void qc.invalidateQueries({ queryKey: qk.materials })
      void qc.invalidateQueries({ queryKey: ['materials', 'detail', file.id] })
      await query.refetch()
      toast.success(trf('已将资料类型设为「{0}」', [docRoleLabel(nextRole)]))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('更新资料类型失败，请稍后重试')))
    } finally {
      setRoleUpdatingId(null)
    }
  }

  const handleResetMerge = async () => {
    if (locked || editing || !data) return
    const resetBase = pendingMerge?.base
    if (resetBase && (resetBase.mindmap_source !== data.mindmap_source || resetBase.revision !== data.revision
      || resetBase.updated_at !== data.updated_at)) {
      toast.warning(tr('导图已更新，请先查看新版本。'))
      return
    }
    if (pendingMerge?.file) return handleToggleFile(pendingMerge.file)
    if (!data.included_count) return
    setBusy('refresh')
    setAiNotice(null)
    try {
      const request = {
        folder_path: folderPath,
        reset_to_merged: true,
        expected_updated_at: data.revision ?? data.updated_at ?? undefined,
      }
      const updated = await updateFolderMindmap(request)
      if (updated?.folder_path !== data.folder_path || updated.is_custom_edited || !hasBranches(updated.mindmap_source)) {
        toast.warning(tr('未能确认合并结果，请重新加载导图。'))
        return
      }
      qc.setQueryData(queryKey, updated)
      toast.success(tr('已按当前范围重新合并导图'))
    } catch (err) {
      if (err instanceof ApiRequestError && err.status === 409) void query.refetch()
      toast.error(getApiErrorMessage(err, tr('刷新合并失败，请稍后重试')))
    } finally {
      setBusy(null)
    }
  }

  const handleReorganizeAI = async () => {
    if (locked || editing || !data || !data.included_count) return
    if (custom) {
      setAiNotice(reorganizationNotice('custom_preserved'))
      return
    }
    setBusy('ai')
    setAiNotice(null)
    try {
      const updated = await reorganizeFolderMindmap(folderPath)
      if (activeFolder.current !== folderPath) {
        void qc.invalidateQueries({ queryKey })
        return
      }
      const status = updated?.reorganization_status
      const valid = updated?.folder_path === data.folder_path && hasBranches(updated.mindmap_source)
      const latest = qc.getQueryData<FolderMindmapResponse>(queryKey)
      if (latest && latest.mindmap_source !== data.mindmap_source && latest.mindmap_source !== updated?.mindmap_source) {
        setAiNotice(reorganizationNotice('changed'))
      } else if (valid && updated.reorganized_by_ai === true && (status === 'generated' || !status)
        && !updated.is_custom_edited && (!updated.source_kind || updated.source_kind === 'ai')
        && hasBranches(updated.mindmap_source, true)) {
        qc.setQueryData(queryKey, updated)
        toast.success(tr('已按知识逻辑完成重组'))
      } else {
        // Legacy failures can contain a fresh deterministic preview. Keep the
        // displayed map unless the server explicitly reports a newer edit.
        if (valid && (status === 'changed' || status === 'custom_preserved')) {
          qc.setQueryData(queryKey, updated)
          setPendingMerge(null)
        }
        const msg = reorganizationNotice(status === 'generated' || updated?.reorganized_by_ai ? 'invalid' : status)
        setAiNotice(msg)
        toast.info(msg)
      }
    } catch (err) {
      if (activeFolder.current !== folderPath) return
      const msg = tr('未能确认重组结果，请重新加载导图后再试。')
      setAiNotice(msg)
      toast.error(getApiErrorMessage(err, msg))
    } finally {
      setBusy(null)
    }
  }

  const handleToggleEdit = () => {
    if (!data || locked) return
    setAiNotice(null)
    if (editing) {
      setEditBase(null)
      setDraftSource(data.mindmap_source)
    } else {
      setEditBase(data)
      setDraftSource(data.mindmap_source)
      setEditSubMode('visual')
    }
  }

  const handleSaveEdit = async () => {
    if (locked || !data || !editing) return
    if (editConflict) {
      toast.warning(tr('导图已在别处更新，请复制当前草稿后查看新版本。'))
      return
    }
    const trimmed = draftSource.trim()
    if (!trimmed) {
      toast.warning(tr('思维导图源码不能为空'))
      return
    }
    if (!hasBranches(trimmed)) {
      toast.warning(tr('请保留 mindmap 标记、根节点和至少一个有效分支。'))
      return
    }
    setBusy('save')
    try {
      const request = {
        folder_path: folderPath,
        mindmap_source: trimmed,
        expected_updated_at: editBase?.revision ?? editBase?.updated_at ?? undefined,
      }
      const updated = await updateFolderMindmap(request)
      if (updated?.folder_path !== data.folder_path || !updated.is_custom_edited || !hasBranches(updated.mindmap_source)) {
        toast.warning(tr('未能确认保存结果，已保留当前草稿。'))
        return
      }
      qc.setQueryData(queryKey, updated)
      if (activeFolder.current !== folderPath) return
      setEditBase(null)
      toast.success(tr('文件夹思维导图已保存'))
    } catch (err) {
      if (err instanceof ApiRequestError && err.status === 409) void query.refetch()
      toast.error(getApiErrorMessage(err, tr('保存文件夹导图失败，请稍后重试')))
    } finally {
      setBusy(null)
    }
  }

  const handleExportNote = async () => {
    if (locked || editing || !hasMap) return
    setBusy('export')
    try {
      const res = await exportFolderMindmapToNote(folderPath)
      if (!res?.ok || !Number.isSafeInteger(res.note_id) || res.note_id <= 0) {
        toast.warning(tr('未能确认导出结果，请先到笔记中查看。'))
        return
      }
      try {
        const fetched = await getNote(res.note_id)
        if (fetched) await adoptServerNote(fetched)
        else void syncEngine.syncAll()
      } catch {
        void syncEngine.syncAll()
      }
      void qc.invalidateQueries({ queryKey: ['notes'] })
      const targetRoute = `/notes?noteId=${res.note_id}`
      toast.success(tr('已导出到笔记'), {
        description: res.title,
        actions: [
          {
            label: tr('打开笔记'),
            onClick: () => navigate(targetRoute),
            variant: 'secondary',
          },
        ],
      })
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('导出到笔记失败，请稍后重试')))
    } finally {
      setBusy(null)
    }
  }

  const summaryLine = (() => {
    if (!data) return ''
    if (data.skipped_exam_count > 0) {
      return trf('已纳入 {0} 份教材/笔记 · 自动跳过 {1} 份试卷', [
        data.included_count,
        data.skipped_exam_count,
      ])
    }
    return trf('已纳入 {0} 份教材/笔记', [data.included_count])
  })()

  const activeSource = editing ? draftSource : (data?.mindmap_source ?? '')

  return (
    <section
      className={s.reader}
      aria-label={trf('{0} · 文件夹思维导图', [folderTitle])}
    >
      <div className={s.readerBar}>
        {onExpandShelf && (
          <IconButton label={tr('展开资料库列表')} size="sm" className={s.desktopShelfBtn} onClick={onExpandShelf}>
            <PanelLeftOpen />
          </IconButton>
        )}
        <Button size="sm" variant="ghost" icon={<ArrowLeft />} onClick={onBack}>
          {tr('返回')}
        </Button>
        <span className={s.folderMindmapBarPath} title={folderPath}>
          <GitBranch size={13} aria-hidden />
          <span>{folderPath}</span>
        </span>
        <span className={s.spacer} />
      </div>

      <div className={s.readerScroll}>
        <div className={s.folderMindmapWrap}>
          <header className={s.folderMindmapHead}>
            <div className={s.folderMindmapTitleRow}>
              <h1 className={s.folderMindmapTitle}>
                {trf('{0} · 文件夹思维导图', [folderTitle])}
              </h1>
              {custom && (
                <span className={s.folderMindmapTag}>{tr('已手动编辑')}</span>
              )}
              {savedAI && hasMap && (
                <span className={s.folderMindmapTag} data-tone="ai">
                  {tr('AI 逻辑重组')}
                </span>
              )}
              {distilledOriginLabel && (
                <span className={s.folderMindmapTag} data-mindmap-origin={data?.mindmap_origin ?? undefined}>
                  {distilledOriginLabel}
                </span>
              )}
            </div>

            {data && (
              <div className={s.folderMindmapStatusRow}>
                <span className={s.folderMindmapStatusPill}>{summaryLine}</span>
                {data.skipped_other_count > 0 && (
                  <span className={s.folderMindmapSubPill}>
                    {trf('另有 {0} 份已手动排除', [data.skipped_other_count])}
                  </span>
                )}
              </div>
            )}

            {(data || showPatternTab) && (
              <div className={s.folderMindmapToolbar}>
                {showPatternTab && (
                  <Segmented
                    size="sm"
                    ariaLabel={tr('视图切换')}
                    value={activeView}
                    onChange={next => {
                      if (next === 'patterns' && editing) setEditBase(null)
                      setViewMode(next)
                    }}
                    options={[
                      { value: 'mindmap', label: tr('导图') },
                      { value: 'patterns', label: isDatedExam ? tr('考法') : tr('题型') },
                    ]}
                  />
                )}

                {data && activeView === 'mindmap' && (
                  <>
                <Popover
                  open={scopeOpen}
                  onOpenChange={setScopeOpen}
                  width={380}
                  align="start"
                  trigger={
                    <Button
                      size="sm"
                      variant="secondary"
                      icon={<SlidersHorizontal />}
                      iconRight={<ChevronDown />}
                      disabled={editing || (busy !== null && busy !== 'scope')}
                    >
                      {tr('调整纳入范围')}
                    </Button>
                  }
                >
                  <div className={s.scopePopover}>
                    <div className={s.scopePopoverHead}>
                      <span className={s.scopePopoverTitle}>{tr('纳入文件夹导图的资料')}</span>
                      <span className={s.scopePopoverCount}>
                        {trf('{0}/{1} 已纳入', [data.included_count, data.files.length])}
                      </span>
                    </div>
                    {data.files.length === 0 ? (
                      <p className={s.scopePopoverEmpty}>{tr('该文件夹下暂无资料。')}</p>
                    ) : (
                      <ul className={s.scopeFileList}>
                        {data.files.map(file => {
                          const role = normalizeDocRole(file.doc_role)
                          const label = file.display_name || file.title
                          return (
                            <li
                              key={file.id}
                              className={s.scopeFileRow}
                              data-included={file.included || undefined}
                            >
                              <label className={s.scopeFileCheck}>
                                <input
                                  type="checkbox"
                                  checked={file.included}
                                  disabled={locked || editing}
                                  aria-label={trf('纳入资料：{0}', [label])}
                                  onChange={() => {
                                    if (savedAI) {
                                      setScopeOpen(false)
                                      setPendingMerge({ base: data, file })
                                    } else void handleToggleFile(file)
                                  }}
                                />
                                <span className={s.scopeFileInfo}>
                                  <span className={s.scopeFileName} title={label}>
                                    {label}
                                  </span>
                                  {(file.sub_folder || file.chapter_count > 0) && (
                                    <span className={s.scopeFileMeta}>
                                      {file.sub_folder ? file.sub_folder : ''}
                                      {file.sub_folder && file.chapter_count > 0 ? ' · ' : ''}
                                      {file.chapter_count > 0
                                        ? trf('{0} 章节', [file.chapter_count])
                                        : ''}
                                    </span>
                                  )}
                                </span>
                              </label>
                              <Menu
                                align="end"
                                trigger={
                                  <button
                                    type="button"
                                    className={s.scopeRoleBtn}
                                    data-role={role}
                                    disabled={locked || editing}
                                    aria-label={trf('更改「{0}」的资料类型', [label])}
                                  >
                                    <span>{docRoleLabel(role)}</span>
                                    <ChevronDown size={11} aria-hidden />
                                  </button>
                                }
                                items={DOC_ROLE_OPTIONS.map(opt => ({
                                  key: opt.value,
                                  label: tr(opt.label),
                                  icon: role === opt.value ? <Check /> : undefined,
                                  onSelect: () => void handleChangeFileRole(file, opt.value),
                                }))}
                              />
                            </li>
                          )
                        })}
                      </ul>
                    )}
                    {onOpenMaterial && data.files.length > 0 && (
                      <p className={s.scopePopoverFoot}>
                        {tr('默认只纳入教材。可手动勾选笔记、参考资料和试卷。')}
                      </p>
                    )}
                  </div>
                </Popover>

                <Button
                  size="sm"
                  variant="secondary"
                  icon={<RefreshCw />}
                  loading={busy === 'refresh'}
                  disabled={locked || editing || !data.included_count}
                  onClick={() => {
                    if (custom || savedAI) setPendingMerge({ base: data })
                    else void handleResetMerge()
                  }}
                >
                  {tr('刷新合并')}
                </Button>

                <Button
                  size="sm"
                  variant="secondary"
                  icon={<Sparkles />}
                  loading={busy === 'ai'}
                  disabled={locked || editing || data.included_count === 0}
                  onClick={() => void handleReorganizeAI()}
                >
                  {tr('AI 按知识逻辑重组')}
                </Button>

                <Button
                  size="sm"
                  variant={editing ? 'primary' : 'secondary'}
                  icon={editing ? <X /> : <Pencil />}
                  disabled={locked}
                  onClick={handleToggleEdit}
                >
                  {editing ? tr('取消编辑') : tr('编辑导图')}
                </Button>

                <Button
                  size="sm"
                  variant="secondary"
                  icon={busy === 'export' ? <Loader2 className={s.ocrSpin} /> : <BookmarkPlus />}
                  disabled={locked || editing || !hasMap}
                  onClick={() => void handleExportNote()}
                >
                  {tr('导出到笔记')}
                </Button>
                  </>
                )}
              </div>
            )}
          </header>

          {activeView === 'patterns' && patternMap ? (
            <div className={s.folderMindmapBody}>
              <ExamPatternMapPanel
                data={patternMap}
                onOpenMaterial={onOpenMaterial}
                onPracticePattern={handlePracticePattern}
              />
            </div>
          ) : query.isLoading ? (
            <div className={s.folderMindmapBody}>
              <Skeleton height={22} width="38%" />
              <Skeleton height={280} radius={12} />
            </div>
          ) : !data ? (
            <Notice
              tone="danger"
              title={tr('无法加载文件夹思维导图')}
              actions={
                <Button size="sm" onClick={() => void query.refetch()}>
                  {tr('重试')}
                </Button>
              }
            >
              {getApiErrorMessage(query.error, tr('暂时连不上服务器，请稍后重试。'))}
            </Notice>
          ) : (
            <div className={s.folderMindmapBody}>
              <FolderDistillationBar folderPath={folderPath} />
              {query.isError && (
                <Notice tone="warning" actions={<Button size="sm" onClick={() => void query.refetch()}>{tr('重试')}</Button>}>
                  {tr('刷新失败，仍显示上次加载的导图。')}
                </Notice>
              )}
              {aiNotice && (
                <Notice tone="ink" role="status" actions={
                  <Button size="sm" variant="ghost" disabled={locked || editing} onClick={() => {
                    void query.refetch().then(result => { if (result.isSuccess) setAiNotice(null) })
                  }}>{tr('重新加载')}</Button>
                }>{aiNotice}</Notice>
              )}
              {editConflict && (
                <Notice tone="warning" role="alert">{tr('导图已在别处更新，请复制当前草稿后查看新版本。')}</Notice>
              )}

              {data.included_count === 0 && (
                <Notice tone="warning" title={tr('当前未纳入任何资料')}>
                  {tr('该文件夹中的资料可能全部为试卷或已被手动排除。点击「调整纳入范围」即可勾选纳入或修改资料类型。')}
                </Notice>
              )}
              {data.included_count > 0 && !hasMap && !editing && (
                <Notice tone="warning">{tr('暂无可用的导图分支，请检查资料正文或刷新合并。')}</Notice>
              )}

              {editing && (
                <div className={s.folderMindmapEditor}>
                  <div className={s.folderMindmapEditorHead}>
                    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                      <div role="tablist" aria-label={tr('文件夹导图编辑模式')} style={{ display: 'inline-flex', gap: 2, padding: 2, borderRadius: 8, background: 'var(--mx-sunken)', border: '0.5px solid var(--mx-hairline)' }}>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={editSubMode === 'visual'}
                          onClick={() => setEditSubMode('visual')}
                          style={{
                            border: 'none',
                            borderRadius: 6,
                            padding: '3px 10px',
                            fontSize: 12,
                            fontWeight: 500,
                            cursor: 'pointer',
                            background: editSubMode === 'visual' ? 'var(--mx-surface)' : 'transparent',
                            color: editSubMode === 'visual' ? 'var(--mx-text)' : 'var(--mx-text-2)',
                            boxShadow: editSubMode === 'visual' ? '0 1px 2px rgba(0,0,0,0.1)' : 'none',
                          }}
                        >
                          {tr('图形编辑')}
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={editSubMode === 'code'}
                          onClick={() => setEditSubMode('code')}
                          style={{
                            border: 'none',
                            borderRadius: 6,
                            padding: '3px 10px',
                            fontSize: 12,
                            fontWeight: 500,
                            cursor: 'pointer',
                            background: editSubMode === 'code' ? 'var(--mx-surface)' : 'transparent',
                            color: editSubMode === 'code' ? 'var(--mx-text)' : 'var(--mx-text-2)',
                            boxShadow: editSubMode === 'code' ? '0 1px 2px rgba(0,0,0,0.1)' : 'none',
                          }}
                        >
                          {tr('源码编辑')}
                        </button>
                      </div>
                      {editSubMode === 'code' && (
                        <span className={s.folderMindmapEditorLabel}>
                          {tr('Mermaid 思维导图源码')}
                        </span>
                      )}
                    </div>
                    <div className={s.folderMindmapEditorActions}>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={locked}
                        onClick={handleToggleEdit}
                      >
                        {tr('取消')}
                      </Button>
                      <Button
                        size="sm"
                        variant="primary"
                        icon={<Save />}
                        loading={busy === 'save'}
                        disabled={locked || editConflict}
                        onClick={() => void handleSaveEdit()}
                      >
                        {tr('保存导图')}
                      </Button>
                    </div>
                  </div>
                  {editSubMode === 'code' && (
                    <textarea
                      className={s.folderMindmapTextarea}
                      aria-label={tr('编辑文件夹思维导图源码')}
                      value={draftSource}
                      readOnly={busy === 'save'}
                      onChange={e => setDraftSource(e.target.value)}
                      rows={10}
                      spellCheck={false}
                    />
                  )}
                </div>
              )}

              {(editing ? activeSource.trim() : hasMap) && (
                <RichVisualBlock
                  lang="mindmap"
                  kind="mermaid"
                  autoPreview
                  code={activeSource}
                  externalEditing={editing && editSubMode === 'visual' && busy !== 'save'}
                  onRequestExternalEdit={() => {
                    if (locked) return
                    if (editing) setEditSubMode('visual')
                    else handleToggleEdit()
                  }}
                  onDraftCodeChange={next => setDraftSource(next)}
                >
                  <pre>{activeSource}</pre>
                </RichVisualBlock>
              )}
            </div>
          )}
        </div>
      </div>
      <Confirm
        open={pendingMerge !== null}
        onOpenChange={open => { if (!open) setPendingMerge(null) }}
        title={tr('用目录合并版替换当前导图？')}
        description={pendingMerge?.file
          ? trf('调整「{0}」的纳入范围会清除已保存的 AI 导图。需要保留时，请先取消并导出到笔记。', [pendingMerge.file.display_name])
          : tr('刷新合并会替换当前保存的导图。需要保留时，请先取消并导出到笔记。')}
        confirmLabel={tr('替换并合并')}
        onConfirm={handleResetMerge}
      />
    </section>
  )
}
