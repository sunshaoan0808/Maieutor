import { useMemo, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  ArrowRight, BookOpenCheck, CheckCircle2,
  CircleHelp, ClipboardCheck, Compass, LockKeyhole,
  Network, RefreshCcw, Route as RouteIcon, ChevronDown, Settings2,
} from 'lucide-react'
import { Button, Notice, Page, PageHeader } from '../../ui'
import { usePageChrome } from '../../app/shell/shellStore'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  getLearningRoadmap, type LearningRoadmap, type RoadmapChoice,
  type RoadmapNode, type RoadmapStatus,
} from '../../services/learningRoadmapApi'
import { tr } from '../../i18n'
import s from './roadmap.module.css'
import { RoadmapSetupPanel } from './RoadmapSetupPanel'
import { RoadmapCanvas } from './RoadmapCanvas'
import { RoadmapMap } from './RoadmapMap'
import { AdaptivePlanPanel } from './AdaptivePlanPanel'
import { InterviewPracticePanel } from './InterviewPracticePanel'
import { confirmedAiCourseV2 } from './courseLabel'
import { GoalOutcomePanel } from './GoalOutcomePanel'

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
  // Templates remain available for draft generation, but pilot directions
  // are not separate user learning routes.
  return value === 'auto' || /^goal:[1-9]\d*$/.test(value ?? '')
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

function NodeDetails({ node, onNavigate }: { node: RoadmapNode; onNavigate: (path: string) => void }) {
  return (
    <section className={s.details} aria-label={tr('节点详情')} key={node.key}>
      <div className={s.detailsTitle}>
        <p className={s.eyebrow}>{tr('当前节点')}</p>
        <h2>{node.title}</h2>
        <StateTag node={node}/>
      </div>
      <div className={s.nodePrimaryAction}>
        <Button variant="primary" size="sm" onClick={() => onNavigate(node.action.path)}>
          {tr(node.action.label)} <ArrowRight size={15} aria-hidden="true" />
        </Button>
        {node.review_due && <Button variant="secondary" size="sm" onClick={() => onNavigate('/review')}>{tr('复习到期 · 去复习')}</Button>}
      </div>
      <div className={s.detailsSection}>
        <h3>{tr('为什么学')}</h3>
        <div className={`${s.markdownBody} ${s.nodeIntro}`}><ReactMarkdown remarkPlugins={[remarkGfm]}>{node.why}</ReactMarkdown></div>
      </div>
      <div className={s.detailsSection}>
        <h3>{tr('当前判断依据')}</h3>
        <p className={s.reasonText}>{node.status_reason}</p>
        {node.task_count > 0 && <p className={s.muted}>{tr('关联学习任务')}：{node.task_count}</p>}
      </div>
      <details className={s.nodeDisclosure}>
        <summary><span>{tr('完成条件')}</span><ChevronDown size={15} aria-hidden="true" /></summary>
        <div className={s.markdownBody}><ReactMarkdown remarkPlugins={[remarkGfm]}>{node.assessment_criteria}</ReactMarkdown></div>
      </details>
      <details className={s.nodeDisclosure}>
        <summary><span>{tr('面试与实践验收')}</span><ChevronDown size={15} aria-hidden="true" /></summary>
        <InterviewPracticePanel nodeKey={node.key} nodeTitle={node.title} />
      </details>
      <details className={s.nodeDisclosure}>
        <summary><span>{tr('先修与学习证据')}</span><ChevronDown size={15} aria-hidden="true" /></summary>
      <div className={s.detailsSection}>
        <h3>{tr('建议先修（不作为硬门槛）')}</h3>
        {node.suggested_prerequisites.length === 0
          ? <p className={s.muted}>{tr('无需预先完成指定节点')}</p>
          : <p className={s.muted}>{node.suggested_prerequisites.join(' · ')}</p>}
        {node.blocked && <p className={s.blocked}>{tr('已确认先修尚无充分证据，建议先补对应知识。')}</p>}
        {node.dependency_warning && <p className={s.blocked}>{tr('检测到先修关系循环，暂不作为硬限制。')}</p>}
        {node.confirmed_prerequisites.length > 0 && (
          <p className={s.muted}>
            <Network size={14} aria-hidden="true" /> {tr('个人知识图谱中有已确认先修')}：{node.confirmed_prerequisites.join(' · ')}
          </p>
        )}
      </div>
      <div className={s.detailsSection}>
        <h3>{tr('五维能力证据')}</h3>
        <div className={s.dimensions}>
          {Object.entries(node.dimensions).map(([key, dimension]) => (
            <div className={s.dimension} key={key}>
              <span>{dimension.label}</span>
              <strong>{dimension.direct_count > 0
                ? tr('有直接证据') + ` · ${dimension.direct_count}`
                : tr('待实测')}</strong>
            </div>
          ))}
        </div>
        <p className={s.smallPrint}>{tr('AI Coding 生成项目不算独立实现；证据不足时不推定掌握度。')}</p>
      </div>
      <div className={s.detailsSection}>
        <h3>{tr('可追溯学习证据')}</h3>
        {node.diagnostic_evidence && (
          <div className={s.diagnosticEvidence}>
            <strong>{tr('摸底回答')}</strong>
            <span>{node.diagnostic_evidence.feedback || tr('已记录摸底回答')}</span>
            <small>{tr('摸底不会单次认证“已掌握”')} · {node.diagnostic_evidence.hint_used ? tr('使用过提示') : tr('未记录提示')}</small>
          </div>
        )}
        {node.evidence.length === 0 ? (
          <div className={s.emptyEvidence}>
            <LockKeyhole size={16} aria-hidden="true" />
            <span>{tr('尚无与该节点准确匹配的个人概念练习证据。')}</span>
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
        {node.evidence_counts.direct > node.evidence.length && (
          <p className={s.smallPrint}>{tr('仅展示最近的部分证据，详细记录请到掌握度页面查看。')}</p>
        )}
      </div>
      </details>
      <div className={s.actions}>
        <Button variant="secondary" size="sm" onClick={() => onNavigate('/mastery')}>{tr('查看掌握证据')}</Button>
        <Button variant="ghost" size="sm" onClick={() => onNavigate('/graph')}>{tr('查看知识关联')}</Button>
      </div>
    </section>
  )
}

export function RoadmapPage() {
  usePageChrome({ title: '学习路线图' })
  const navigate = useNavigate()
  const location = useLocation()
  const [params, setParams] = useSearchParams()
  const importedText = (location.state as { roadmapOutline?: unknown } | null)?.roadmapOutline
  const initialImport = typeof importedText === 'string' ? importedText : undefined
  const [canvasOpen, setCanvasOpen] = useState(() => Boolean(initialImport || params.get('draft')))
  const storedDraftId = Number(params.get('draft')) || null
  const closeCanvas = () => {
    setCanvasOpen(false)
    const next = new URLSearchParams(params)
    next.delete('draft')
    setParams(next, { replace: true })
    navigate({ pathname: location.pathname, search: next.toString() ? '?' + next.toString() : '' }, { replace: true, state: null })
  }
  const choice = isChoice(params.get('view')) ? params.get('view') as RoadmapChoice : 'auto'
  const [selected, setSelected] = useState<string | null>(null)
  const linkGoalId = Number(params.get('goal_id')) || undefined
  const query = useQuery({
    queryKey: ['learning-roadmap', 'current', choice, linkGoalId],
    queryFn: () => getLearningRoadmap(choice, linkGoalId),
    retry: false, staleTime: 30_000,
  })
  const data = query.data
  const activeNode = useMemo(() => findRoadmapNode(data, selected), [data, selected])
  const nextNode = useMemo(
    () => data?.summary.next_node_key
      ? data.stages.flatMap(stage => stage.nodes).find(node => node.key === data.summary.next_node_key)
      : undefined,
    [data],
  )

  const pickChoice = (value: RoadmapChoice) => {
    setParams(value === 'auto' ? {} : { view: value })
    setSelected(null)
  }
  const pickNode = (key: string) => { setSelected(key) }
  return (
    <Page width="wide">
      <div className={s.page}>
        <PageHeader
          kicker={<><RouteIcon size={15} aria-hidden="true" /> {tr('个人学习路径')}</>}
          title={tr('学习路线图')}
          lead={tr('先看下一步，再按自己的节奏逐个完成。')}
        />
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
            <p>{tr('创建学习目标后，可以使用教练 /roadmap 规划并确认自己的学习路线。')}</p>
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
            <section className={s.headCard} aria-label={tr('当前学习方向与下一步')}>
              <div className={s.headContent}>
                <div className={s.overline}>{tr('当前学习方向')} · {data.confirmed && data.active_version
                  ? tr('已确认版本') + ' #' + data.active_version.version : tr('只读候选')}
                  {confirmedAiCourseV2(data) && <> · {tr('AI 应用开发课程 V2')}</>}
                </div>
                <div className={s.directionLine}>
                  <h2>{data.direction.title}</h2>
                  <label className={s.choiceLabel}>
                    <span>{tr('切换目标或方向')}</span>
                    <select aria-label={tr('切换目标或方向')} value={choice}
                      onChange={event => pickChoice(event.target.value as RoadmapChoice)}>
                      <option value="auto">{tr('按当前目标推荐')}</option>
                      {data.goal_options.map(goal => <option key={goal.id} value={`goal:${goal.id}`}>
                        {goal.title}{goal.id === data.goal?.id && confirmedAiCourseV2(data) ? ' · ' + tr('课程 V2') : ''}
                      </option>)}
                    </select>
                  </label>
                </div>
                <div className={s.statRow} aria-label={tr('学习进度口径')}>
                  <span><strong>{data.summary.mastered}/{data.summary.required_total}</strong> {tr('节点已掌握')}</span>
                  <progress value={data.summary.mastered} max={Math.max(data.summary.required_total, 1)} aria-label={tr('必修节点掌握进度')} />
                </div>
                <details className={s.routeTools} open={!data.confirmed}>
                  <summary><Settings2 size={14} aria-hidden="true" />{tr('路线管理与详细说明')} <ChevronDown size={14} aria-hidden="true" /></summary>
                  <p className={s.headDescription}>{data.direction.reason}</p>
                  <div className={s.setupEntry}>
                    <RoadmapSetupPanel roadmap={data} onConfirmed={() => query.refetch()} />
                    <Button size="sm" variant="secondary" onClick={() => setCanvasOpen(true)}>
                      {tr('编辑路线 / 导入方案')}
                    </Button>
                    {data.confirmed && data.active_version && (
                      <span>{tr('方向已冻结；新证据只更新节点状态')}</span>
                    )}
                    <span>{data.summary.with_direct_evidence}/{data.summary.required_total} {tr('个必修节点有直接练习证据')}</span>
                  </div>
                </details>
              </div>
              <div className={s.nextCard}>
                <span className={s.eyebrow}>{tr('推荐下一步')}</span>
                {nextNode ? (
                  <>
                    <strong>{nextNode.title}</strong>
                    <span className={s.muted}>{nextNode.status_label} · {data.stages.find(stage => stage.nodes.some(n => n.key === nextNode.key))?.title}</span>
                    <Button size="sm" variant="primary" onClick={() => {
                      pickNode(nextNode.key)
                    }}>
                      {tr('查看下一节点')} <ArrowRight size={14} aria-hidden="true"/>
                    </Button>
                  </>
                ) : <strong>{tr('当前必修节点都已有充分证据')}</strong>}
              </div>
            </section>


            <AdaptivePlanPanel roadmap={data} onTasksChanged={() => query.refetch()} />
            {data.goal?.id && <GoalOutcomePanel key={data.goal.id} goalId={data.goal.id} />}
            <div className={s.columns}>
              <RoadmapMap stages={data.stages}
                selectedKey={activeNode?.key ?? null}
                currentKey={data.summary.next_node_key}
                onSelect={(key) => setSelected(key)}/>
              <div className={s.detailColumn}>
                {activeNode && <NodeDetails node={activeNode} onNavigate={navigate}/>}
              </div>
            </div>
            <details className={s.footnote}>
              <summary>{tr('关于掌握度与学习证据')}</summary>
              <p>{tr('路线状态只从本人现有证据派生；学习时长、自述与 AI Coding 结果不自动证明掌握。')}</p>
              <p>{data.summary.progress_denominator}</p>
              <p>{data.summary.mastered_definition}</p>
            </details>
          </>
        ) : null}
      </div>
    </Page>
  )
}
