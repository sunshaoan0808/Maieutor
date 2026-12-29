import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowRight,
  ArrowUpRight,
  BookmarkPlus,
  CalendarDays,
  CheckCircle2,
  Compass,
  Download,
  FileWarning,
  GitBranch,
  Loader2,
  RefreshCw,
  Route as RouteIcon,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-react'
import { tr, trf } from '../../i18n'
import {
  exportMaterialDistillationSkill,
  exportMaterialMindmapToNote,
  getMaterialWorkspace,
  prepareMaterialWorkspace,
  type MaterialChapter,
  type MaterialWorkspace,
} from '../../services/materialApi'
import { getApiErrorMessage } from '../../services/apiClient'
import type { scheduleMaterialRoute } from '../../services/learningApi'
import { PlanProposalSheet } from '../learning/PlanProposalSheet'
import { QUESTION_TYPES } from '../wrong/wrongModel'
import { getNote } from '../../services/noteApi'
import { adoptServerNote } from '../../sync/adoptServerNote'
import { syncEngine } from '../../sync/SyncEngine'
import { BrandMark, Button, Notice, Segmented, toast } from '../../ui'
import { RichVisualBlock } from '../../ui/RichVisualBlock'
import {
  BookDistillationBar,
  ChapterDistillationBar,
  useMaterialDistillation,
} from './DistillationProgressBar'
import {
  QuestionDistillationPill,
  useQuestionDistillationSources,
} from './QuestionDistillationPill'
import s from './materialWorkspace.module.css'

function hasMapNodes(source: string) {
  return source.split('\n').slice(2).some(line => {
    const label = line.trim()
    return label && !label.startsWith('%%') && !label.startsWith('::') && label !== '待拆解章节'
  })
}

function workspaceMindmapOriginLabel(origin?: string | null): string | null {
  switch (origin) {
    case 'distillation': return tr('基于蒸馏底座')
    case 'hybrid': return tr('蒸馏 + 章节骨架')
    case 'custom': return tr('已自定义导图')
    case 'outline': return tr('章节目录骨架')
    default: return null
  }
}

function priorityLabel(priority: string, skippable: boolean): string {
  if (skippable) return tr('可跳过')
  if (priority === 'core') return tr('核心主干')
  if (priority === 'optional') return tr('按需查阅')
  return tr('推荐学习')
}

function chapterMetaText(ch: MaterialChapter): string {
  const parts: string[] = []
  if (ch.page_start && ch.page_end) parts.push(`P.${ch.page_start}–${ch.page_end}`)
  else if (ch.page_start) parts.push(`P.${ch.page_start}`)
  if (ch.content_status === 'pending') parts.push(tr('点击按需提取'))
  else if (ch.content_status === 'scanned') parts.push(tr('扫描页'))
  return parts.join(' · ')
}

function ChapterHighlights({ chapters }: { chapters: MaterialChapter[] }) {
  const hasPoints = chapters.some(ch => ch.ai_summary?.key_points.length)
  return (
    <details className={s.highlights}>
      <summary>{hasPoints ? tr('本章要点') : tr('练习方向')}</summary>
      {chapters.map(ch => {
        const summary = ch.ai_summary!
        const practice = summary.question_types.map(kind => {
          const type = QUESTION_TYPES.find(item => item.value === kind)
          return type ? tr(type.label) : kind
        })
        return (
          <div key={ch.id}>
            {ch.parent_id != null && <strong>{ch.title}</strong>}
            {summary.key_points.length > 0 && (
              <ul>{summary.key_points.map((point, i) => <li key={i}>{point}</li>)}</ul>
            )}
            {practice.length > 0 && <p>{trf('可以练习：{0}', [practice.join(' · ')])}</p>}
          </div>
        )
      })}
      <small>{tr('AI 整理，请以原文为准。')}</small>
    </details>
  )
}

function WorkspacePreparingCard({ mode }: { mode: 'loading' | 'preparing' }) {
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    setElapsed(0)
    const id = window.setInterval(() => {
      setElapsed(v => v + 1)
    }, 1000)
    return () => window.clearInterval(id)
  }, [mode])

  const activeStep = mode === 'loading' ? 0 : elapsed < 3 ? 0 : elapsed < 8 ? 1 : 2
  const progressPct =
    mode === 'loading'
      ? Math.min(48, 22 + elapsed * 8)
      : Math.min(93, Math.round(18 + 75 * (1 - Math.exp(-elapsed / 9))))

  const steps = [
    { label: tr('梳理文档结构'), hint: tr('读取标题与核心段落') },
    { label: tr('提炼知识脉络'), hint: tr('识别重点与前后逻辑') },
    { label: tr('绘制导图与导读'), hint: tr('生成思维导图与学习顺序') },
  ]

  return (
    <div className={s.prepCard} role="status" aria-live="polite" aria-label={tr('正在提取章节…')}>
      <div className={s.prepHero}>
        <div className={s.prepLogoOrb} aria-hidden>
          <svg className={s.prepOrbitRing} viewBox="0 0 76 76" fill="none">
            <circle cx="38" cy="38" r="34" stroke="currentColor" strokeOpacity="0.1" strokeWidth="2" />
            <path
              d="M38 4 A34 34 0 0 1 72 38"
              stroke="url(#mx-prep-grad)"
              strokeWidth="2.5"
              strokeLinecap="round"
            />
            <path
              d="M38 72 A34 34 0 0 1 4 38"
              stroke="url(#mx-prep-grad-2)"
              strokeWidth="2"
              strokeLinecap="round"
              strokeOpacity="0.55"
            />
            <defs>
              <linearGradient id="mx-prep-grad" x1="38" y1="4" x2="72" y2="38" gradientUnits="userSpaceOnUse">
                <stop stopColor="var(--mx-accent, #c25e3e)" />
                <stop offset="1" stopColor="var(--mx-accent, #c25e3e)" stopOpacity="0.15" />
              </linearGradient>
              <linearGradient id="mx-prep-grad-2" x1="38" y1="72" x2="4" y2="38" gradientUnits="userSpaceOnUse">
                <stop stopColor="var(--mx-accent, #c25e3e)" />
                <stop offset="1" stopColor="var(--mx-accent, #c25e3e)" stopOpacity="0" />
              </linearGradient>
            </defs>
          </svg>
          <div className={s.prepLogoTile}>
            <BrandMark size={26} live spark sparkTone="live" />
          </div>
        </div>
        <div className={s.prepHeadText}>
          <strong className={s.prepTitle}>
            {mode === 'loading' ? tr('正在载入导图与导读…') : tr('正在提取章节与构建导图…')}
          </strong>
          <span className={s.prepSub}>
            {steps[activeStep].hint}
            {elapsed > 0 ? ` · ${trf('已用 {0}s', [elapsed])}` : ''}
          </span>
        </div>
      </div>

      <div
        className={s.prepTrack}
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={progressPct}
      >
        <div className={s.prepFill} style={{ width: `${progressPct}%` }} />
      </div>

      <div className={s.prepSteps}>
        {steps.map((step, idx) => {
          const state = idx < activeStep ? 'done' : idx === activeStep ? 'active' : 'pending'
          return (
            <div key={step.label} className={s.prepStep} data-state={state}>
              <span className={s.prepStepDot} aria-hidden>
                {state === 'done' ? <CheckCircle2 size={13} strokeWidth={2} /> : idx + 1}
              </span>
              <span className={s.prepStepLabel}>{step.label}</span>
            </div>
          )
        })}
      </div>

      <div className={s.prepGhostMap} aria-hidden>
        <span className={s.prepGhostRoot} />
        <span className={s.prepGhostStem} />
        <div className={s.prepGhostBranches}>
          <span className={s.prepGhostNode} />
          <span className={s.prepGhostNode} />
          <span className={s.prepGhostNode} />
        </div>
      </div>
    </div>
  )
}

export function MaterialWorkspacePanel({
  materialId,
  view,
  analyzedChapters,
  onSchedule,
  onDiscuss,
}: {
  materialId: number
  view: 'mindmap' | 'roadmap'
  analyzedChapters?: MaterialChapter[]
  onSchedule?: (ids: number[]) => ReturnType<typeof scheduleMaterialRoute>
  onDiscuss?: () => void
}) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [mindmapMode, setMindmapMode] = useState<'merged' | 'outline'>('merged')
  const [intentOpen, setIntentOpen] = useState(false)
  const [userIntent, setUserIntent] = useState('')
  const [preparing, setPreparing] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [exportingSkill, setExportingSkill] = useState(false)
  const [scheduling, setScheduling] = useState(false)
  const [proposalId, setProposalId] = useState<number | null>(null)
  const [planned, setPlanned] = useState(false)
  const routeRef = useRef<HTMLElement>(null)
  const autoPreparedRef = useRef<number | null>(null)

  const workspaceQuery = useQuery<MaterialWorkspace>({
    queryKey: ['material', 'workspace', materialId],
    queryFn: () => getMaterialWorkspace(materialId),
    staleTime: 20_000,
  })
  const distillationQuery = useMaterialDistillation(materialId)
  const questionSourcesQuery = useQuestionDistillationSources(materialId)

  const workspace = workspaceQuery.data
  const loaded = Boolean(workspace)
  useEffect(() => {
    if (loaded && view === 'roadmap') routeRef.current?.scrollIntoView?.({ block: 'start' })
  }, [loaded, view])

  const applyWorkspace = useCallback((prepared: MaterialWorkspace) => {
    qc.setQueryData(['material', 'workspace', materialId], prepared)
    void qc.invalidateQueries({ queryKey: ['materials', materialId, 'chapters'] })
    void qc.invalidateQueries({ predicate: q => q.queryKey[0] === 'material-first-lesson' && q.queryKey[2] === materialId })
    setPlanned(false)
  }, [materialId, qc])

  // Zero-approval-wall auto-prepare: when opening workspace on a material whose route/outline
  // hasn't been prepared yet, prepare it automatically once without blocking forms or draft walls.
  useEffect(() => {
    if (!workspace || preparing || autoPreparedRef.current === materialId) return
    const needsPrepare =
      workspace.outline_status === 'pending'
      || !workspace.goal_id
      || workspace.dynamic_roadmap.steps.length === 0
    if (!needsPrepare) return
    autoPreparedRef.current = materialId
    setPreparing(true)
    void prepareMaterialWorkspace(materialId)
      .then(applyWorkspace)
      .catch(err => {
        toast.error(getApiErrorMessage(err, tr('资料准备失败，请稍后重试')))
      })
      .finally(() => setPreparing(false))
  }, [applyWorkspace, materialId, preparing, workspace])

  const chapterMap = useMemo(() => {
    const map = new Map<number, MaterialChapter>()
    for (const ch of workspace?.chapters ?? []) map.set(ch.id, ch)
    return map
  }, [workspace?.chapters])

  // The reader's chapter query carries the analysis; route steps use top-level IDs
  // and may be reordered, so never attach notes by position or title alone.
  const highlights = useMemo(() => {
    const groups = new Map<number, MaterialChapter[]>()
    for (const chapter of analyzedChapters ?? []) {
      const summary = chapter.ai_summary
      if (!summary || !(summary.key_points.length || summary.question_types.length)) continue
      const current = chapterMap.get(chapter.id)
      if (!current || current.title !== chapter.title) continue
      const id = current.parent_id ?? current.id
      const group = groups.get(id) ?? []
      group.push(chapter)
      groups.set(id, group)
    }
    return groups
  }, [analyzedChapters, chapterMap])

  const handleReprepare = async (forceRefresh: boolean) => {
    if (preparing) return
    setPreparing(true)
    try {
      const prepared = await prepareMaterialWorkspace(materialId, {
        user_intent: userIntent.trim() || undefined,
        force_refresh: forceRefresh,
      })
      applyWorkspace(prepared)
      if (!prepared.dynamic_roadmap.steps.length) {
        toast.warning(tr('暂无可用章节，未生成学习路线。请检查资料正文或重新提取。'))
        return
      }
      if (prepared.roadmap_status !== 'generated' || prepared.dynamic_roadmap.generated_by !== 'ai') {
        toast.info(prepared.roadmap_status === 'retained'
          ? tr('本次未生成新路线，已保留原路线。')
          : tr('本次未完成 AI 重排，可先按目录学习。'))
        return
      }
      setIntentOpen(false)
      toast.success(tr('学习路线已更新并直接生效'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('生成学习路线失败，请稍后重试')))
    } finally {
      setPreparing(false)
    }
  }

  const handleExportMergedNote = async () => {
    if (exporting) return
    setExporting(true)
    try {
      const res = await exportMaterialMindmapToNote(materialId, { scope: 'merged' })
      if (!Number.isSafeInteger(res?.note_id) || res.note_id <= 0 || res.material_id !== materialId || res.scope !== 'merged') {
        toast.warning(tr('未能确认导出结果，请先到笔记中查看。'))
        return
      }
      try {
        const fetched = await getNote(res.note_id)
        if (fetched) await adoptServerNote(fetched)
        else void syncEngine.syncAll()
      } catch {
        // The server already created a note. A sync retry must not export it twice.
        void syncEngine.syncAll()
      }
      void qc.invalidateQueries({ queryKey: ['notes'] })
      toast.success(tr('已导出全书总导图到笔记'), {
        description: res.title,
        actions: [
          {
            label: tr('打开笔记'),
            onClick: () => navigate(`/notes?noteId=${res.note_id}`),
            variant: 'secondary',
          },
        ],
      })
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('导出导图失败，请稍后重试')))
    } finally {
      setExporting(false)
    }
  }

  const handleExportSkill = async () => {
    if (exportingSkill) return
    setExportingSkill(true)
    try {
      const file = await exportMaterialDistillationSkill(materialId)
      toast.success(tr('已导出知识 Skill (SKILL.md)'), { description: file })
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('导出知识 Skill 失败，请稍后重试')))
      void qc.invalidateQueries({ queryKey: ['material', 'distillation', materialId] })
    } finally {
      setExportingSkill(false)
    }
  }

  const openChapterCoach = (chapterId: number) => {
    navigate(`/?material_id=${materialId}&chapter_id=${chapterId}`)
  }

  if (workspaceQuery.isLoading) {
    return (
      <div className={s.wrap}>
        <WorkspacePreparingCard mode="loading" />
      </div>
    )
  }

  if (workspaceQuery.isError || !workspace) {
    return (
      <div className={s.wrap}>
        <Notice tone="danger" title={tr('无法加载资料学习总览')}>
          <p>{getApiErrorMessage(workspaceQuery.error, tr('请稍后重试'))}</p>
          <Button size="sm" variant="secondary" onClick={() => void workspaceQuery.refetch()}>
            <RefreshCw size={14} aria-hidden /> {tr('重试')}
          </Button>
        </Notice>
      </div>
    )
  }

  const hasStudiedMaps = workspace.chapters_with_mindmap > 0
  const hasDistilledMaps = (workspace.chapters_from_distillation ?? 0) > 0
    || workspace.mindmap_origin === 'distillation'
    || workspace.mindmap_origin === 'hybrid'
  const hasRichMergedMap = (hasStudiedMaps || hasDistilledMaps) && hasMapNodes(workspace.merged_mindmap_source)
  const canSwitchMindmapMode = hasStudiedMaps
    || (hasDistilledMaps && hasMapNodes(workspace.merged_mindmap_source) && workspace.merged_mindmap_source !== workspace.book_mindmap_source)
  const hasRoute = workspace.dynamic_roadmap.steps.length > 0
  const routeIds = workspace.dynamic_roadmap.steps.filter(step => !step.skippable).map(step => step.chapter_id)
  const schedule = async () => {
    if (!onSchedule || scheduling || preparing) return
    if (planned) return navigate('/goals')
    setScheduling(true)
    try {
      const result = await onSchedule(routeIds)
      if (result.status === 'already_planned') {
        setPlanned(true)
        toast.info(tr('这份资料已经安排过学习任务'))
      } else if (result.proposal_id) {
        setProposalId(result.proposal_id)
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error, tr('排期失败，请稍后重试')))
      void workspaceQuery.refetch()
    } finally {
      setScheduling(false)
    }
  }
  const aiRoute = hasRoute && workspace.dynamic_roadmap.generated_by === 'ai'
  const routeTitle = tr('本书章节导读')
  const activeMindmapSource =
    mindmapMode === 'merged' && hasRichMergedMap
      ? workspace.merged_mindmap_source
      : workspace.book_mindmap_source
  const showMap = hasMapNodes(activeMindmapSource)
  const displayedMindmapOrigin = workspace.mindmap_origin
    ? (mindmapMode === 'outline' && canSwitchMindmapMode ? 'outline' : workspace.mindmap_origin)
    : null
  const mindmapOriginLabel = workspaceMindmapOriginLabel(displayedMindmapOrigin)
  const mapTitle = (
    <h2 className={s.sectionTitle}>
      <GitBranch size={16} aria-hidden />
      {tr('全书知识导图')}
      {mindmapOriginLabel && (
        <span
          className={
            displayedMindmapOrigin === 'distillation' || displayedMindmapOrigin === 'hybrid'
              ? s.reorderedBadge
              : s.stepBadge
          }
          data-mindmap-origin={displayedMindmapOrigin ?? undefined}
        >
          {mindmapOriginLabel}
        </span>
      )}
      {hasStudiedMaps && mindmapMode === 'merged' && (
        <span className={s.sectionSub}>{trf('已合并 {0} 章的学习导图', [workspace.chapters_with_mindmap])}</span>
      )}
    </h2>
  )
  const mapActions = (
    <>
      {canSwitchMindmapMode && (
        <Segmented size="sm" ariaLabel={tr('导图视图切换')} value={mindmapMode} onChange={setMindmapMode}
          options={[
            { value: 'merged', label: tr('全书合并总导图') },
            { value: 'outline', label: tr('原始大纲骨架') },
          ]}
        />
      )}
      <Button size="sm" variant="secondary" disabled={exporting || !hasMapNodes(workspace.merged_mindmap_source)}
        onClick={() => void handleExportMergedNote()}>
        {exporting ? <Loader2 size={14} className={s.spin} aria-hidden /> : <BookmarkPlus size={14} aria-hidden />}
        {tr('导出总导图到笔记')}
      </Button>
      <Button size="sm" variant="secondary" disabled={exportingSkill}
        onClick={() => void handleExportSkill()}>
        {exportingSkill ? <Loader2 size={14} className={s.spin} aria-hidden /> : <Download size={14} aria-hidden />}
        {tr('导出知识 Skill')}
      </Button>
    </>
  )

  return (
    <div className={s.wrap}>
      {workspace.is_scanned && (
        <Notice tone="warning" title={tr('检测到纯图片扫描版 PDF')}>
          <p>
            <FileWarning size={14} className={s.inlineIcon} aria-hidden />
            {tr('当前文件未检测到可选文字层，建议优先上传带文字层 PDF 或 Markdown；也可以直接进入任意章节，把正在学的那一页截图粘贴到教练对话中逐节精讲。')}
          </p>
        </Notice>
      )}

      {workspace.ground_truth_warning && (
        <Notice tone="ink" title={tr(workspace.doc_role === 'notes' ? '个人笔记与权威资料隔离提示' : '资料核对提示')}>
          <p>{workspace.ground_truth_warning}</p>
        </Notice>
      )}

      <div className={s.distillStrip}>
        <BookDistillationBar materialId={materialId} data={distillationQuery.data} collapsibleByDefault />
        <QuestionDistillationPill materialId={materialId} prefetched={questionSourcesQuery.data} />
      </div>

      <section className={s.section} aria-label={tr('全书知识导图')}>
        {showMap ? (
          <RichVisualBlock lang="mindmap" kind="mermaid" autoPreview code={activeMindmapSource}
            compactMindmap={{ title: mapTitle, actions: mapActions }}>
            <pre>{activeMindmapSource}</pre>
          </RichVisualBlock>
        ) : preparing ? (
          <WorkspacePreparingCard mode="preparing" />
        ) : (
          <Notice tone="warning" title={tr('暂无可用的导图分支')}>
            <p>{tr('请检查资料正文或重新提取章节。')}</p>
            <Button size="sm" variant="secondary" onClick={() => void handleReprepare(false)}>{tr('重试')}</Button>
          </Notice>
        )}
      </section>
      {(hasRoute || showMap) && (
        <section ref={routeRef} className={s.section} aria-label={routeTitle}>
          <div className={s.sectionHead}>
            <div>
              <h2 className={s.sectionTitle}>
                <RouteIcon size={16} aria-hidden />
                <span>{routeTitle}</span>
                {aiRoute && workspace.dynamic_roadmap.reordered && (
                  <span className={s.reorderedBadge}>
                    <Sparkles size={11} aria-hidden />
                    {tr('已按知识依赖重排')}
                  </span>
                )}
              </h2>
              <p className={s.sectionSub}>
                {hasRoute && workspace.dynamic_roadmap.summary}
              </p>
            </div>
            <div className={s.headActions}>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => navigate('/roadmap')}
              >
                <span>{tr('对比全局路线')}</span>
                <ArrowUpRight size={14} aria-hidden />
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={preparing || scheduling}
                onClick={() => setIntentOpen(v => !v)}
              >
                <SlidersHorizontal size={14} aria-hidden />
                <span>{tr('调整路线')}</span>
              </Button>
              {onSchedule && routeIds.length > 0 && (
                <Button size="sm" variant="secondary" disabled={preparing} loading={scheduling} onClick={() => void schedule()}>
                  <CalendarDays size={14} aria-hidden />
                  {planned ? tr('查看学习任务') : tr('按路线排期')}
                </Button>
              )}
            </div>
          </div>

          {workspace.roadmap_status === 'retained' && (
            <Notice tone="warning" title={tr('本次未生成新路线，已保留原路线。')} />
          )}
          {intentOpen && (
            <div className={s.intentBox}>
              <input
                type="text"
                className={s.intentInput}
                value={userIntent}
                onChange={e => setUserIntent(e.target.value)}
                placeholder={tr('例如：两周后要考矩阵分解，基础概念我已经学过，重点攻破应用题')}
                onKeyDown={e => {
                  if (e.nativeEvent.isComposing || e.keyCode === 229) return
                  if (e.key === 'Enter') void handleReprepare(true)
                }}
              />
              <Button size="sm" variant="primary" disabled={preparing} onClick={() => void handleReprepare(true)}>
                {preparing ? <Loader2 size={14} className={s.spin} aria-hidden /> : <Compass size={14} aria-hidden />}
                <span>{tr('按目标重排')}</span>
              </Button>
            </div>
          )}

          {preparing && !hasRoute ? (
            <div className={s.preparingRow} role="status">
              <Loader2 size={15} className={s.spin} aria-hidden />
              <span>{tr('正在分析目录结构与概念依赖，生成动态学习路线…')}</span>
            </div>
          ) : !hasRoute ? (
            <Notice tone="warning" title={tr('暂无可用章节，未生成学习路线。')}>
              <p>{tr('请检查资料正文或重新提取章节。')}</p>
              <Button size="sm" variant="secondary" onClick={() => void handleReprepare(false)}>{tr('重试')}</Button>
            </Notice>
          ) : (
            <ol className={s.routeList}>
              {workspace.dynamic_roadmap.steps.map(step => {
                const ch = chapterMap.get(step.chapter_id)
                const notes = highlights.get(step.chapter_id)
                const prereqNames = step.prerequisites
                  .map(pid => chapterMap.get(pid)?.title)
                  .filter(Boolean) as string[]
                return (
                  <li
                    key={step.chapter_id}
                    className={s.routeStep}
                    data-skippable={step.skippable ? 'true' : undefined}
                    data-priority={step.priority}
                  >
                    <div className={s.stepOrder}>{step.order}</div>
                    <div className={s.stepBody}>
                      <div className={s.stepTitleRow}>
                        <span className={s.stepTitle}>{step.title}</span>
                        <span className={s.stepBadge} data-priority={step.skippable ? 'skip' : step.priority}>
                          {priorityLabel(step.priority, step.skippable)}
                        </span>
                        {(ch?.has_mindmap || Boolean(ch?.distilled_mindmap_source)) && (
                          <span className={s.stepDoneBadge}>
                            <CheckCircle2 size={11} aria-hidden />
                            {tr('已有导图')}
                          </span>
                        )}
                        {ch && <span className={s.stepPages}>{chapterMetaText(ch)}</span>}
                      </div>
                      <p className={s.stepReason}>{step.skip_reason || step.reason}</p>
                      <div className={s.stepDistillRow}>
                        <ChapterDistillationBar
                          materialId={materialId}
                          chapterId={step.chapter_id}
                          variant="inline"
                          data={distillationQuery.data}
                        />
                        <QuestionDistillationPill
                          materialId={materialId}
                          chapterId={step.chapter_id}
                          prefetched={questionSourcesQuery.data}
                          compact
                        />
                      </div>
                      {prereqNames.length > 0 && (
                        <p className={s.stepPrereq}>
                          {tr('建议前置：')} {prereqNames.join(' · ')}
                        </p>
                      )}
                      {notes && <ChapterHighlights chapters={notes} />}
                    </div>
                    <Button
                      size="sm"
                      variant={step.skippable ? 'ghost' : 'secondary'}
                      onClick={() => openChapterCoach(step.chapter_id)}
                    >
                      <span>{step.skippable ? tr('按需进入') : tr('进入本章')}</span>
                      <ArrowRight size={13} aria-hidden />
                    </Button>
                  </li>
                )
              })}
            </ol>
          )}
        </section>
      )}
      {proposalId !== null && <PlanProposalSheet proposalId={proposalId} onClose={() => setProposalId(null)}
        onConfirmed={() => setPlanned(true)} onDiscuss={onDiscuss} routeSchedule />}
    </div>
  )
}
