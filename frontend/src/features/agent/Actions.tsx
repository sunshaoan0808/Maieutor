import { useState, type ReactNode } from 'react'
import { ChevronDown, Clock, Network, Target, ThumbsDown, ThumbsUp, Zap } from 'lucide-react'
import { Badge, Button, Chip, Dialog, Empty, Notice, Popover, Segmented, Skeleton, Textarea } from '../../ui'
import type {
  AgentAction,
  AgentActionDraftResponse,
  AgentGoalContext,
  AgentGoalContextItem,
  AgentKernelActionDraftResponse,
  AgentNegativeReasonCode,
} from '../../services/agentApi'
import type { AssociationRecallResponse, ConceptAssociation } from '../../services/associationApi'
import { ConceptConnectionPractice } from './ConceptConnectionPractice'
import { NEGATIVE_REASONS, PRIORITY, type NegativeOutcome } from './agentModel'
import s from './agent.module.css'

/* ---------------- 当前目标 ---------------- */

const count = (items?: AgentGoalContextItem[]) => (items ?? []).length

export function GoalPanel({
  ctx,
  loading,
  focusLoading,
  onFocus,
  onNavigate,
}: {
  ctx: AgentGoalContext | null | undefined
  loading: boolean
  focusLoading: boolean
  onFocus: () => void
  onNavigate: (route: string) => void
}) {
  const goal = ctx?.active_goal
  const focus = ctx?.today_focus
  const flags = ctx?.risk_flags ?? {}
  const sc = ctx?.supporting_context ?? {}
  const support = [
    ...(sc.notes ?? []).slice(0, 2).map(i => ({ ...i, kind: '笔记' })),
    ...(sc.wrong_questions ?? []).slice(0, 2).map(i => ({ ...i, kind: '错题' })),
  ]

  return (
    <section className={s.panel} aria-labelledby="agent-goal">
      <div className={s.panelHead}>
        <h2 id="agent-goal" className={s.panelTitle}>
          <Target aria-hidden />
          当前目标
        </h2>
        <Button size="sm" variant="ghost" className={s.pushEnd} onClick={() => onNavigate(goal?.route || ctx?.goal_creation?.route || '/goals')}>
          打开目标
        </Button>
      </div>
      {loading ? (
        <div className={s.panelBody}>
          <Skeleton height={112} radius={8} />
        </div>
      ) : !goal ? (
        <Empty
          align="start"
          className={s.panelEmpty}
          icon={<Target />}
          title={ctx?.goal_creation?.title || '创建当前主目标'}
          body={ctx?.goal_creation?.message || '当前没有活跃目标。先创建一个目标，教练会把任务、笔记、错题和复习记录整理到同一处。'}
          actions={
            <Button size="sm" variant="primary" onClick={() => onNavigate('/goals')}>
              创建目标
            </Button>
          }
        />
      ) : (
        <div className={s.panelBody}>
          <div className={s.goal}>
            <div className={s.goalMain}>
              <p className={s.goalTitle}>{goal.title}</p>
              <div className={s.chips}>
                {goal.deadline && <Badge tone="ink">截止 {goal.deadline}</Badge>}
                {goal.target_level && <Badge variant="outline">{goal.target_level}</Badge>}
                <span className={s.meta}>
                  待办 {goal.progress?.pending_task_count ?? 0} · 今日 {goal.progress?.today_task_count ?? 0} · 已完成 {goal.progress?.completed_today_count ?? 0}
                </span>
                {Boolean(goal.progress?.overdue_task_count) && <Badge tone="danger">过期 {goal.progress?.overdue_task_count}</Badge>}
              </div>
              <div className={s.chips}>
                {flags.no_daily_plan && <Badge tone="warning">无今日计划</Badge>}
                {flags.review_debt_high && <Badge tone="danger">复习积压高</Badge>}
                {flags.goal_stale && <Badge tone="warning">目标偏久未推进</Badge>}
                {!flags.no_daily_plan && !flags.review_debt_high && !flags.goal_stale && <Badge tone="success">无高风险信号</Badge>}
              </div>
            </div>
            {focus && (
              <div className={s.focus}>
                <span className={s.colTitle}>今天最小且有用的一步</span>
                <p className={s.focusTitle}>{focus.title}</p>
                <p className={s.meta}>
                  {focus.estimated_minutes} 分钟 · {focus.reason}
                </p>
                <Button size="sm" variant="primary" loading={focusLoading} onClick={onFocus}>
                  {focus.requires_confirmation ? '生成草案' : '开始行动'}
                </Button>
              </div>
            )}
          </div>

          <div className={s.goalEvidence}>
            <div>
              <p className={s.colTitle}>判断依据</p>
              {(ctx?.evidence ?? []).length === 0 ? (
                <p className={s.meta}>—</p>
              ) : (
                <div className={s.chips}>
                  {ctx?.evidence?.map(e => (
                    <span key={e} className={s.evidenceChip}>
                      {e}
                    </span>
                  ))}
                </div>
              )}
            </div>
            <div>
              <p className={s.colTitle}>
                相关上下文
                <span className={s.meta}>
                  笔记 {count(sc.notes)} · 资料 {count(sc.materials)} · 错题 {count(sc.wrong_questions)} · 复习 {count(sc.review_items)}
                </span>
              </p>
              {support.length === 0 ? (
                <p className={s.meta}>暂未找到直接支持该目标的笔记或错题。</p>
              ) : (
                <ul className={s.support}>
                  {support.map(item => (
                    <li key={`${item.kind}-${item.id}`}>
                      <b>{item.kind}</b>
                      {item.route ? (
                        <button type="button" className={s.linkLike} onClick={() => onNavigate(String(item.route))}>
                          {String(item.title || item.id || '—')}
                        </button>
                      ) : (
                        <span>{String(item.title || item.id || '—')}</span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  )
}

/* ---------------- 下一步行动 ---------------- */

const NEGATIVE_OUTCOMES: Array<{ value: NegativeOutcome; label: string }> = [
  { value: 'later', label: '稍后' },
  { value: 'useless', label: '无用' },
  { value: 'dismissed', label: '不再提醒' },
]

function FeedbackPopover({ onSend }: { onSend: (outcome: NegativeOutcome, reason: AgentNegativeReasonCode) => void }) {
  const [open, setOpen] = useState(false)
  const [outcome, setOutcome] = useState<NegativeOutcome>('later')
  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      width="17rem"
      align="end"
      trigger={
        <Button size="sm" variant="ghost" icon={<ThumbsDown />}>
          不合适
        </Button>
      }
    >
      <div className={s.feedback}>
        <Segmented size="sm" block ariaLabel="怎么处理这条建议" value={outcome} onChange={setOutcome} options={NEGATIVE_OUTCOMES} />
        <p className={s.meta}>选一个原因，Agent 下次会参考：</p>
        <div className={s.chips}>
          {NEGATIVE_REASONS.map(r => (
            <Chip
              key={r.key}
              onClick={() => {
                setOpen(false)
                onSend(outcome, r.key)
              }}
            >
              {r.label}
            </Chip>
          ))}
        </div>
      </div>
    </Popover>
  )
}

export function NextActions({
  actions,
  loading,
  draftingId,
  onDraft,
  onHelpful,
  onNegative,
}: {
  actions: AgentAction[]
  loading: boolean
  draftingId: string | null
  onDraft: (action: AgentAction) => void
  onHelpful: (action: AgentAction) => void
  onNegative: (action: AgentAction, outcome: NegativeOutcome, reason: AgentNegativeReasonCode) => void
}) {
  return (
    <section className={s.panel} aria-labelledby="agent-actions">
      <div className={s.panelHead}>
        <h2 id="agent-actions" className={s.panelTitle}>
          <Zap aria-hidden />
          下一步行动
        </h2>
        {actions.length > 0 && <span className={s.panelMeta}>{actions.length} 条</span>}
      </div>
      {loading ? (
        <div className={s.panelBody}>
          <Skeleton height={72} radius={8} />
          <Skeleton height={72} radius={8} style={{ marginTop: 8 }} />
        </div>
      ) : actions.length === 0 ? (
        <Empty align="start" className={s.panelEmpty} icon={<Zap />} title="暂无行动建议" body="刷新感知或完成一些学习记录后，Agent 会给出下一步。" />
      ) : (
        <ul className={s.rows}>
          {actions.map(a => {
            const ex = a.explainability
            return (
              <li key={a.id} className={s.row}>
                <div className={s.rowHead}>
                  <Badge tone={PRIORITY[a.priority]?.tone ?? 'neutral'}>{PRIORITY[a.priority]?.label ?? a.priority}</Badge>
                  <span className={s.meta}>
                    <Clock aria-hidden className={s.inlineIcon} />
                    {a.estimated_minutes} 分钟
                  </span>
                  {ex?.audit?.write_requires_confirmation && <Badge tone="warning">写入需确认</Badge>}
                </div>
                <p className={s.rowTitle}>{a.title}</p>
                <p className={s.rowBody}>{a.reason}</p>
                {ex && (
                  <details className={s.disclosure}>
                    <summary>
                      <ChevronDown aria-hidden />
                      为什么推荐
                    </summary>
                    <div className={s.why}>
                      {ex.summary && <p>{ex.summary}</p>}
                      {(ex.data_signals ?? []).length > 0 && (
                        <div className={s.chips}>
                          {ex.data_signals?.map(sig => (
                            <span key={sig} className={s.evidenceChip}>
                              {sig}
                            </span>
                          ))}
                        </div>
                      )}
                      {(ex.feedback_refs ?? []).length > 0 && (
                        <ul className={s.bullets}>
                          {ex.feedback_refs?.map(ref => (
                            <li key={ref}>{ref}</li>
                          ))}
                        </ul>
                      )}
                      {(ex.reason_adjustments ?? []).length > 0 && (
                        <div className={s.chips}>
                          {ex.reason_adjustments?.map(t => (
                            <Badge key={t} tone="ink">
                              {t}
                            </Badge>
                          ))}
                        </div>
                      )}
                      {ex.adjustment && <p className={s.meta}>{ex.adjustment}</p>}
                      {ex.audit?.write_requires_confirmation && <p className={s.meta}>写入型动作：只生成草案，需你确认后执行。</p>}
                    </div>
                  </details>
                )}
                <div className={s.rowActions}>
                  <Button size="sm" variant={a.priority === 'high' ? 'primary' : 'secondary'} loading={draftingId === a.id} onClick={() => onDraft(a)}>
                    生成草案
                  </Button>
                  <Button size="sm" variant="ghost" icon={<ThumbsUp />} onClick={() => onHelpful(a)}>
                    有帮助
                  </Button>
                  <FeedbackPopover onSend={(outcome, reason) => onNegative(a, outcome, reason)} />
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

/* ---------------- 知识联想 ---------------- */

function evidenceOf(a: ConceptAssociation) {
  return [
    ...(a.evidence?.notes ?? []).map(i => ({ ...i, type: '笔记' })),
    ...(a.evidence?.wrong_questions ?? []).map(i => ({ ...i, type: '错题' })),
    ...(a.prerequisites ?? []).flatMap(p => [
      ...(p.evidence?.notes ?? []).map(i => ({ ...i, type: `先修笔记：${p.name}` })),
      ...(p.evidence?.wrong_questions ?? []).map(i => ({ ...i, type: `先修错题：${p.name}` })),
    ]),
  ]
}

export function AssociationRecall({
  text,
  onTextChange,
  loading,
  result,
  expanded,
  onRecall,
  onToggle,
  onDone,
  onNavigate,
}: {
  text: string
  onTextChange: (v: string) => void
  loading: boolean
  result: AssociationRecallResponse | null
  expanded: Set<number>
  onRecall: () => void
  onToggle: (conceptId: number) => void
  onDone: () => void
  onNavigate: (route: string) => void
}) {
  return (
    <section className={s.panel} aria-labelledby="agent-assoc">
      <div className={s.panelHead}>
        <h2 id="agent-assoc" className={s.panelTitle}>
          <Network aria-hidden />
          知识联想
        </h2>
        <span className={s.panelMeta}>只在你请求时运行</span>
      </div>
      <p className={s.panelLead}>粘贴正在学习的内容，看看它和已有概念、笔记、错题的关联。不会自动创建任务或修改知识状态。</p>
      <div className={s.panelBody}>
        <Textarea
          autoGrow
          rows={3}
          maxLength={2000}
          value={text}
          onChange={e => onTextChange(e.target.value)}
          placeholder="例如：今天开始学贝叶斯定理，公式有点绕。"
          aria-label="要联想的学习内容"
        />
        <div className={s.assocBar}>
          <span className={s.meta}>{text.length}/2000</span>
          <Button variant="primary" size="sm" loading={loading} onClick={onRecall}>
            查找关联
          </Button>
        </div>
        {result &&
          (result.associations.length === 0 ? (
            <Notice tone="ink">暂时没有足够依据推荐关联。</Notice>
          ) : (
            <ul className={s.rows}>
              {result.associations.map(a => {
                const open = expanded.has(a.concept_id)
                const ev = evidenceOf(a)
                return (
                  <li key={a.concept_id} className={s.row}>
                    <div className={s.rowHead}>
                      <span className={s.rowTitle}>{a.concept_name}</span>
                      <Badge>掌握度 {Math.round(Number(a.mastery || 0))}%</Badge>
                      <Button size="sm" variant="ghost" className={s.pushEnd} aria-expanded={open} onClick={() => onToggle(a.concept_id)}>
                        {open ? '收起依据' : '查看依据'}
                      </Button>
                    </div>
                    <p className={s.rowBody}>{a.reason || '相关历史记录提供了依据'}</p>
                    {open &&
                      (ev.length === 0 ? (
                        <p className={s.meta}>暂无可展开的原始记录。</p>
                      ) : (
                        <ul className={s.support}>
                          {ev.map(item => (
                            <li key={`${item.type}-${item.id}`}>
                              <b>{item.type}</b>
                              {item.route ? (
                                <button type="button" className={s.linkLike} onClick={() => onNavigate(item.route!)}>
                                  {item.title || item.knowledge_point || item.id}
                                </button>
                              ) : (
                                <span>{item.title || item.knowledge_point || item.id}</span>
                              )}
                            </li>
                          ))}
                        </ul>
                      ))}
                  </li>
                )
              })}
            </ul>
          ))}
        {result?.nudge && result.nudge.status !== 'completed' && (
          <Button size="sm" variant="ghost" onClick={onDone}>
            已处理这次联想
          </Button>
        )}
        <ConceptConnectionPractice text={text} onNavigate={onNavigate} />
      </div>
    </section>
  )
}

/* ---------------- Draft confirmation ---------------- */

function DraftFact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </>
  )
}

export function DraftDialog({
  draft,
  loading,
  onCancel,
  onConfirm,
}: {
  draft: AgentActionDraftResponse | AgentKernelActionDraftResponse | null
  loading: boolean
  onCancel: () => void
  onConfirm: () => void
}) {
  const kernel = draft != null && 'draft_id' in draft
  const d = draft?.draft
  return (
    <Dialog
      open={draft !== null}
      onOpenChange={v => !v && !loading && onCancel()}
      title={kernel ? '确认 AgentKernel 行动草案' : '确认 Agent 行动草案'}
      description={draft?.action.title}
      width={30}
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={loading}>
            取消
          </Button>
          <Button variant="primary" loading={loading} onClick={onConfirm}>
            确认创建
          </Button>
        </>
      }
    >
      {draft && d && (
        <div className={s.stack}>
          {draft.action.reason && <p className={s.rowBody}>{draft.action.reason}</p>}
          <dl className={s.facts}>
            {kernel && <DraftFact label="来源任务">{(draft as AgentKernelActionDraftResponse).job_id}</DraftFact>}
            <DraftFact label="操作">{d.operation === 'create_task' || kernel ? '创建今日任务' : '跳转执行'}</DraftFact>
            {d.goal_title && <DraftFact label="所属目标">{d.goal_title}</DraftFact>}
            {d.title && <DraftFact label="任务标题">{d.title}</DraftFact>}
            {d.description && <DraftFact label="说明">{d.description}</DraftFact>}
            {d.planned_date && <DraftFact label="计划日期">{d.planned_date}</DraftFact>}
            {d.estimated_minutes ? <DraftFact label="预计时长">{d.estimated_minutes} 分钟</DraftFact> : null}
          </dl>
          <p className={s.meta}>
            {kernel
              ? '确认凭据已持久化；重复点击不会重复创建任务。目标状态变化时，服务端会拒绝旧草案。'
              : 'Agent 只会在你确认后写入任务；如果状态已变化，请先刷新感知。'}
          </p>
        </div>
      )}
    </Dialog>
  )
}
