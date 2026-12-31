import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, BookOpenCheck, CheckCircle2,
  CircleHelp, ClipboardCheck, Compass, LockKeyhole,
  Network, RefreshCcw, ChevronDown, Settings2, Timer,
} from 'lucide-react'
import { Button, Dialog, Empty, Notice, Page, Select, Tabs } from '../../ui'
import { prefersReducedMotion } from '../../ui/motion'
import { usePageChrome } from '../../app/shell/shellStore'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  getLearningRoadmap, type LearningRoadmap, type RoadmapChoice,
  type RoadmapNode, type RoadmapStatus,
} from '../../services/learningRoadmapApi'
import { getLocale, tr, trf } from '../../i18n'
import s from './roadmap.module.css'
import { RoadmapSetupPanel } from './RoadmapSetupPanel'
import { RoadmapCanvas } from './RoadmapCanvas'
import { RoadmapMap } from './RoadmapMap'
import { AdaptivePlanPanel } from './AdaptivePlanPanel'
import { InterviewPracticePanel } from './InterviewPracticePanel'
import { confirmedAiCourseV2 } from './courseLabel'
import { DirectRetest, GoalOutcomePanel } from './GoalOutcomePanel'
import { MaterialMasteryPanel } from './MaterialMasteryPanel'

const STATE_ICON: Record<RoadmapStatus, typeof CircleHelp> = {
  needs_diagnosis: CircleHelp,
  not_started: Compass,
  learning: BookOpenCheck,
  needs_validation: ClipboardCheck,
  mastered: CheckCircle2,
}
const SOURCE_CATEGORY: Record<string, string> = {
  direct: '直接练习', indirect: '间接行为', manual: '用户自述', legacy: '历史数据',
}

function isChoice(value: string | null): value is RoadmapChoice {
  return value === 'auto' || /^goal:[1-9]\d*$/.test(value ?? '')
}

interface RoadmapPageProps {
  /** Embedded in CourseDetailPage: skip page chrome, keep route state local to the embedded pane. */
  embedded?: boolean
  goalId?: number
}

function PilotEntry({ data, onNavigate }: {
  data: LearningRoadmap
  onNavigate: (to: string) => void
}) {
  if (data.direction.key !== 'solder_reliability' || !data.goal?.id) return null
  const nodes = data.stages.flatMap(stage => stage.nodes)
  const next = nodes.find(node => node.key === data.summary.next_node_key && node.material_chapter)
    ?? nodes.find(node => node.material_chapter)
  const chapter = next?.material_chapter
  if (!next || !chapter) return null
  return (
    <section className={s.pilotBanner} aria-label={tr('试点学习入口')}>
      <div className={s.pilotText}>
        <strong>{tr('六阶段试点学习')}</strong>
        <span>
          {tr('下一步')}：{next.title} · {chapter.chapter_title} · {tr('已掌握')} {data.summary.mastered}/{data.summary.required_total}
        </span>
      </div>
      <Button
        size="sm"
        icon={<BookOpenCheck size={14} aria-hidden="true" />}
        onClick={() => onNavigate(`/lesson/${data.goal!.id}/${chapter.chapter_id}`)}
      >
        {tr('进入试点学习')}
      </Button>
    </section>
  )
}

export function findRoadmapNode(data: LearningRoadmap | undefined, key: string | null): RoadmapNode | undefined {
  const nodes = data?.stages.flatMap(stage => stage.nodes) ?? []
  return nodes.find(node => node.key === key) ??
    nodes.find(node => node.key === data?.summary.next_node_key) ??
    nodes[0]
}

function StateTag({ node }: { node: RoadmapNode }) {
  const Icon = STATE_ICON[node.status]
  return (
    <span className={s.stateTag} data-state={node.status}>
      <Icon size={14} aria-hidden="true" />
      {node.status_label}
      {node.review_due && <span className={s.due}>{tr('复习到期')}</span>}
    </span>
  )
}

const LEGACY_NODE_STUDY_DRAFT_PREFIXES = ['请带我学习「', 'Help me study “']

function isDefaultCoachNodePath(raw: string): boolean {
  if (!raw || raw === '/' || raw === '/coach') return true
  if (/^\/(?:coach)?\?draft=/.test(raw)) {
    try {
      const url = new URL(raw, 'http://local.invalid')
      const draft = url.searchParams.get('draft') ?? ''
      return LEGACY_NODE_STUDY_DRAFT_PREFIXES.some(prefix => draft.startsWith(prefix))
    } catch {
      return false
    }
  }
  return false
}

export function resolveRoadmapNodeActionPath(node: RoadmapNode): string {
  if (node.review_due) return '/review'
  const raw = (node.action?.path || '/').trim()
  if (isDefaultCoachNodePath(raw)) {
    const en = getLocale() === 'en-US'
    if (node.status === 'needs_diagnosis' || node.action?.label === '去做诊断') {
      const criteria = node.assessment_criteria?.trim()
      const prompt = en
        ? `Run a quick diagnostic check on “${node.title}”${criteria ? ` (criteria: ${criteria})` : ''}: ask 2–3 progressive questions to locate my exact gaps without giving the answers first.`
        : `请针对「${node.title}」做一次快速摸底诊断${criteria ? `（检验标准：${criteria}）` : ''}：先出 2–3 道由浅入深的小问题摸清我的掌握边界，先不要直接给答案。`
      return `/?draft=${encodeURIComponent(prompt)}`
    }
    return `/?draft=${encodeURIComponent(trf('请带我学习「{0}」', [node.title]))}`
  }
  if (raw.startsWith('/coach?')) {
    return `/?${raw.slice('/coach?'.length)}`
  }
  return raw
}

function NodeDetails({
  node,
  roadmap,
  goalId,
  isCurrentFocus,
  onNavigate,
}: {
  node: RoadmapNode
  roadmap: LearningRoadmap
  goalId?: number
  isCurrentFocus: boolean
  onNavigate: (path: string) => void
}) {
  const dimEntries = Object.entries(node.dimensions ?? {})
  const provenDims = dimEntries.filter(([, d]) => d.direct_count > 0).length
  const primaryLabel = node.review_due ? tr('去复习') : tr(node.action.label)
  const primaryPath = resolveRoadmapNodeActionPath(node)
  const prerequisiteTitles = node.suggested_prerequisites.map(key => (
    roadmap.stages.flatMap(stage => stage.nodes).find(n => n.key === key)?.title
  )).filter(Boolean)
  const bodyRef = useRef<HTMLDivElement | null>(null)
  const prevKeyRef = useRef(node.key)

  useLayoutEffect(() => {
    if (prevKeyRef.current === node.key) return
    prevKeyRef.current = node.key
    const el = bodyRef.current
    if (!el || prefersReducedMotion() || typeof el.animate !== 'function') return
    el.animate(
      [
        { opacity: 0.35, transform: 'translateY(3px)' },
        { opacity: 1, transform: 'translateY(0)' },
      ],
      { duration: 150, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' },
    )
  }, [node.key])

  return (
    <section className={s.details} aria-label={tr('节点详情')}>
      <div ref={bodyRef} className={s.detailsBody}>
        <div className={s.detailsTitle}>
          <div className={s.detailsEyebrowRow}>
            <span className={s.eyebrow}>{isCurrentFocus ? tr('当前重点') : tr('正在查看')}</span>
            <StateTag node={node} />
          </div>
          <h2>{node.title}</h2>
        </div>

        {/* Compact learner-facing signal: progress & prerequisite hint only */}
        <div className={s.nodeQuickMeta}>
          <span>{tr('掌握进度')} <b>{provenDims}/{dimEntries.length || 5}</b></span>
          {prerequisiteTitles.length > 0 && (
            <span>{tr('前置知识')}：{prerequisiteTitles.slice(0, 2).join(' · ')}</span>
          )}
        </div>

        {node.source_current === false && <Notice tone="warning">{tr('章节已变化，保留原版进度，请核对新版资料。')}</Notice>}

        {/* Focused 1 primary + 1 secondary action */}
        <div className={s.nodePrimaryAction}>
          <Button variant="primary" size="sm" onClick={() => onNavigate(primaryPath)}>
            {primaryLabel} <ArrowRight size={15} aria-hidden="true" />
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => onNavigate(`/pomodoro?focus_title=${encodeURIComponent(node.title)}&quick=25`)}
          >
            <Timer size={14} aria-hidden="true" /> {tr('带此节点去专注')}
          </Button>
          {node.material_chapter && (goalId ?? 0) > 0 && (
            <Button
              variant="secondary"
              size="sm"
              title={node.material_chapter.chapter_title}
              onClick={() => onNavigate(`/lesson/${goalId}/${node.material_chapter!.chapter_id}`)}
            >
              <BookOpenCheck size={14} aria-hidden="true" /> {tr('去学这一讲')}
            </Button>
          )}
        </div>

        <details key={`${node.key}:criteria`} className={s.nodeDisclosure}>
          <summary><span>{tr('完成条件')}</span><ChevronDown size={15} aria-hidden="true" /></summary>
          <div className={s.markdownBody}><ReactMarkdown remarkPlugins={[remarkGfm]}>{node.assessment_criteria}</ReactMarkdown></div>
          {node.why && <p>{node.why}</p>}
          {roadmap.direction.key === 'ai_application' && /^v2_[ARGDEI]\d{2}$/.test(node.key) && <div className={s.detailsSection}>
            <h3>{tr('自测与验收')}</h3>
            <InterviewPracticePanel nodeKey={node.key} nodeTitle={node.title} />
          </div>}
        </details>

        <details key={`${node.key}:evidence`} className={s.nodeDisclosure}>
          <summary><span>{tr('学习记录与知识星图')}</span><ChevronDown size={15} aria-hidden="true" /></summary>
          <div className={s.detailsSection}>
            <h3>{tr('掌握情况')}</h3>
            {node.evidence_title && node.evidence_title !== node.title && (
              <p>{tr('对应原节点')}：{node.evidence_title}</p>
            )}
            <div className={s.dimensions}>
              {dimEntries.map(([key, dimension]) => (
                <div className={s.dimension} key={key}>
                  <span>{dimension.label}</span>
                  <strong>{dimension.direct_count > 0
                    ? tr('已通过') + ` · ${dimension.direct_count}`
                    : tr('未测')}</strong>
                </div>
              ))}
            </div>
            <p className={s.smallPrint}>{tr(roadmap.direction.key === 'ai_application'
              ? 'AI 帮写的代码不算自己掌握；没做过自测前暂不判定掌握程度。' : '还没做过自测，暂不判定掌握程度。')}</p>
          </div>

          <div className={s.detailsSection}>
            <h3>{tr('练习记录')}</h3>
            {node.diagnostic_evidence && (
              <div className={s.diagnosticEvidence}>
                <strong>{tr('摸底回答')}</strong>
                <span>{node.diagnostic_evidence.feedback || tr('已记录摸底回答')}</span>
                <small>{tr('摸底仅供参考，不直接算已掌握')} · {node.diagnostic_evidence.hint_used ? tr('用过提示') : tr('未用提示')}</small>
              </div>
            )}
            {node.evidence.length === 0 ? (
              <div className={s.emptyEvidence}>
                <LockKeyhole size={16} aria-hidden="true" />
                <span>{tr('这个知识点还没有练习记录。')}</span>
              </div>
            ) : (
              <ul className={s.evidenceList}>
                {node.evidence.map(item => (
                  <li key={item.id}>
                    <strong>{tr(SOURCE_CATEGORY[item.category] || '其他来源')}</strong>
                    <span>{item.kind} · {item.source_type}
                      {item.source_id ? ` #${item.source_id}` : ''}
                    </span>
                    <small>{item.observed_at ? item.observed_at.slice(0, 10) : tr('时间未知')}
                      {' · '}{item.independent && item.hint_free
                        ? tr('记录为独立无提示') : tr('未证明独立无提示')}
                    </small>
                  </li>
                ))}
              </ul>
            )}
            {node.confirmed_prerequisites.length > 0 && (
              <p className={s.muted}>
                <Network size={14} aria-hidden="true" /> {tr('已确认前置')}：{node.confirmed_prerequisites.join(' · ')}
              </p>
            )}
            <div className={s.actions}>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => onNavigate(node.concept_ids[0] ? `/graph?concept=${node.concept_ids[0]}` : '/graph')}
              >
                {tr('在星图里查看')}
              </Button>
            </div>
          </div>
        </details>
      </div>
    </section>
  )
}

export function RoadmapPage(props: RoadmapPageProps = {}) {
  if (props.embedded) return <RoadmapContent embedded goalId={props.goalId} />
  return <RoadmapPageWithChrome />
}

function RoadmapPageWithChrome() {
  usePageChrome({ title: '学习路线' })
  const [params] = useSearchParams()
  if (params.has('retest_id')) return <DirectRetest key={params.toString()} params={params} />
  return <RoadmapContent />
}

function RoadmapContent({ embedded = false, goalId: propGoalId }: RoadmapPageProps = {}) {
  const navigate = useNavigate()
  const location = useLocation()
  const [params, setParams] = useSearchParams()
  const importedText = (location.state as { roadmapOutline?: unknown } | null)?.roadmapOutline
  const initialImport = typeof importedText === 'string' ? importedText : undefined
  const [canvasOpen, setCanvasOpen] = useState(() => Boolean(initialImport || params.get('draft')))
  const [manageOpen, setManageOpen] = useState(false)
  const [manageTab, setManageTab] = useState<'route' | 'schedule' | 'outcome'>('route')
  const storedDraftId = Number(params.get('draft')) || null
  useEffect(() => {
    if (initialImport || storedDraftId) {
      setCanvasOpen(true)
      setManageOpen(false)
    }
  }, [initialImport, storedDraftId])
  const closeCanvas = () => {
    setCanvasOpen(false)
    const next = new URLSearchParams(params)
    next.delete('draft')
    setParams(next, { replace: true })
    navigate({ pathname: location.pathname, search: next.toString() ? '?' + next.toString() : '' }, { replace: true, state: null })
  }
  const legacyMaterialsJump = params.get('tab') === 'materials'
  const masteryRef = useRef<HTMLElement | null>(null)
  const detailRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (legacyMaterialsJump) {
      masteryRef.current?.scrollIntoView?.({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start' })
    }
  }, [legacyMaterialsJump])
  const choice = isChoice(params.get('view')) ? params.get('view') as RoadmapChoice : 'auto'
  const [selected, setSelected] = useState<string | null>(null)
  const linkGoalId = embedded ? propGoalId : (Number(params.get('goal_id')) || undefined)
  const query = useQuery({
    queryKey: ['learning-roadmap', 'current', choice, linkGoalId],
    queryFn: () => getLearningRoadmap(choice, linkGoalId),
    retry: false, staleTime: 30_000,
  })
  const data = query.data
  const activeNode = useMemo(() => findRoadmapNode(data, selected), [data, selected])
  const isActiveCurrentFocus = Boolean(
    activeNode && activeNode.key === (data?.summary.next_node_key ?? data?.stages[0]?.nodes[0]?.key),
  )
  const activePrimaryLabel = activeNode
    ? (activeNode.review_due ? tr('去复习') : tr(activeNode.action.label))
    : ''
  const activePrimaryPath = activeNode ? resolveRoadmapNodeActionPath(activeNode) : '/'
  const scrollToDetails = () => {
    detailRef.current?.scrollIntoView?.({
      behavior: prefersReducedMotion() ? 'auto' : 'smooth',
      block: 'start',
    })
  }
  const routeOptions = useMemo(() => {
    if (!data) return []
    return [
      {
        value: 'auto',
        label: data.direction.title,
        hint: tr('当前方向'),
      },
      ...data.goal_options.map(goal => ({
        value: `goal:${goal.id}`,
        label: goal.title,
        hint: goal.id === data.goal?.id && confirmedAiCourseV2(data) ? tr('标准课程') : undefined,
      })),
    ]
  }, [data])

  const pickChoice = (value: RoadmapChoice) => {
    if (embedded) {
      setParams(prev => {
        const next = new URLSearchParams(prev)
        if (value === 'auto') next.delete('view')
        else next.set('view', value)
        return next
      }, { replace: true })
    } else {
      setParams(value === 'auto' ? {} : { view: value })
    }
    setSelected(null)
  }

  const content = (
    <>
      <div className={s.page}>
        {/* Single clean top bar: route switcher + single manage button */}
        <header className={s.compactBar}>
          <div className={s.compactLeft}>
            {data ? (
              <div className={s.routePickerWrap}>
                <Select
                  ariaLabel={tr('切换目标或方向')}
                  className={s.routeTitleSelect}
                  contentClassName={s.routeSelectContent}
                  align="start"
                  value={choice}
                  onValueChange={v => pickChoice(v as RoadmapChoice)}
                  options={routeOptions}
                />
                <span className={s.routeVersionTag}>
                  {data.confirmed && data.active_version
                    ? `${tr('已确认')} v${data.active_version.version}`
                    : tr('候选')}
                </span>
              </div>
            ) : (
              <h1 className={s.compactHeading}>{tr('学习路线图')}</h1>
            )}
          </div>

          <div className={s.compactRight}>
            {data && !canvasOpen && (
              <Button size="sm" variant="secondary" onClick={() => setManageOpen(true)}>
                <Settings2 size={14} aria-hidden="true" /> {tr('管理')}
              </Button>
            )}
          </div>
        </header>

        {query.isLoading ? (
          <div className={s.loading} role="status">{tr('正在读取目标与学习证据…')}</div>
        ) : query.isError ? (
          <Notice tone="danger" title={tr('学习路线暂时不可用')}>
            <p>{getApiErrorMessage(query.error, '请稍后重试。')}</p>
            <Button size="sm" variant="secondary" onClick={() => void query.refetch()}>
              <RefreshCcw size={14} aria-hidden="true" /> {tr('重新加载')}
            </Button>
          </Notice>
        ) : data && !data.goal && !data.goal_options.length && !data.confirmed ? (
          <Notice title={tr('还没有学习路线')}>
            <p>{tr('可以直接提问或从资料开始学习，需要保存长期路线时再创建目标。')}</p>
            <Button size="sm" variant="primary" onClick={() => navigate('/')}>
              {tr('直接提问')}
            </Button>
            <Button size="sm" variant="secondary" onClick={() => navigate('/goals')}>
              {tr('创建学习目标')}
            </Button>
          </Notice>
        ) : data && canvasOpen ? (
          <RoadmapCanvas roadmap={data} initialImport={initialImport} initialDraftId={storedDraftId}
            onClose={closeCanvas}
            onDraft={id => { const next = new URLSearchParams(params); if (id) next.set('draft', String(id)); else next.delete('draft'); setParams(next, { replace: true }) }}
            onConfirmed={() => query.refetch()} />
        ) : data ? (
          <>
            <PilotEntry data={data} onNavigate={navigate} />
            <div className={s.columns}>
              <RoadmapMap
                stages={data.stages}
                selectedKey={activeNode?.key ?? null}
                currentKey={data.summary.next_node_key}
                scopeKey={`${choice}:${data.goal?.id ?? 'dir'}`}
                onSelect={key => setSelected(key)}
              />
              {activeNode && (
                <div
                  className={s.mobileNodeBar}
                  data-mobile-node-bar="true"
                  role="region"
                  aria-label={isActiveCurrentFocus ? tr('当前重点') : tr('正在查看')}
                >
                  <div className={s.mobileNodeInfo}>
                    <span className={s.mobileNodeEyebrow}>
                      {isActiveCurrentFocus ? tr('当前重点') : tr('正在查看')}
                    </span>
                    <strong className={s.mobileNodeTitle}>{activeNode.title}</strong>
                  </div>
                  <div className={s.mobileNodeActions}>
                    <Button size="sm" variant="secondary" onClick={scrollToDetails}>
                      {tr('查看详情')}
                    </Button>
                    <Button size="sm" variant="primary" onClick={() => navigate(activePrimaryPath)}>
                      {activePrimaryLabel} <ArrowRight size={14} aria-hidden="true" />
                    </Button>
                  </div>
                </div>
              )}
              <div ref={detailRef} className={s.detailColumn}>
                {activeNode && (
                  <NodeDetails
                    node={activeNode}
                    roadmap={data}
                    goalId={data.goal?.id ?? 0}
                    isCurrentFocus={isActiveCurrentFocus}
                    onNavigate={navigate}
                  />
                )}
              </div>
            </div>

            {/* Unified Management Dialog: keeps all low-frequency settings off the main stage */}
            <Dialog
              open={manageOpen}
              onOpenChange={setManageOpen}
              width={48}
              title={tr('路线与学习管理')}
              description={tr('编辑路线结构、调整每周时间预算或设置目标验收方式。')}
            >
              <div className={s.manageBody}>
                <Tabs
                  value={manageTab}
                  onValueChange={v => setManageTab(v as 'route' | 'schedule' | 'outcome')}
                  ariaLabel={tr('管理分类')}
                  items={[
                    { value: 'route', label: tr('路线规划') },
                    { value: 'schedule', label: tr('日程与预算') },
                    { value: 'outcome', label: tr('验收方式') },
                  ]}
                />

                {manageTab === 'route' && (
                  <div className={s.manageSection}>
                    <p className={s.headDescription}>{data.direction.reason}</p>
                    <div className={s.setupEntry}>
                      <RoadmapSetupPanel roadmap={data} onConfirmed={() => query.refetch()} />
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => {
                          setManageOpen(false)
                          setCanvasOpen(true)
                        }}
                      >
                        {tr('编辑路线 / 导入方案')}
                      </Button>
                    </div>
                    <p className={s.smallPrint}>
                      {tr('路线状态只从本人现有证据派生；学习时长、自述与 AI Coding 结果不自动证明掌握。')}
                      {' '}{data.summary.progress_denominator} · {data.summary.mastered_definition}
                    </p>
                  </div>
                )}

                {manageTab === 'schedule' && (
                  <AdaptivePlanPanel roadmap={data} onTasksChanged={() => query.refetch()} />
                )}

                {manageTab === 'outcome' && (
                  data.goal?.id ? (
                    <GoalOutcomePanel key={data.goal.id} goalId={data.goal.id} />
                  ) : (
                    <Empty
                      align="start"
                      icon={<ClipboardCheck size={18} aria-hidden="true" />}
                      title={tr('请先选择或创建学习目标')}
                      body={tr('验收方式需要绑定具体学习目标。请在顶部下拉框切换到一个已有目标，或前往目标页新建后再配置。')}
                      actions={
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => {
                            setManageOpen(false)
                            navigate('/goals')
                          }}
                        >
                          {tr('前往学习目标')}
                        </Button>
                      }
                    />
                  )
                )}
              </div>
            </Dialog>
          </>
        ) : null}
      </div>
      {!canvasOpen && (
        <section ref={masteryRef} id="roadmap-material-mastery" aria-label={tr('章节与资料掌握')}>
          <MaterialMasteryPanel embedded />
        </section>
      )}
    </>
  )
  if (embedded) return content
  return <Page width="wide">{content}</Page>
}
