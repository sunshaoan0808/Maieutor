import { Bug, Play, Radio, RotateCcw, Square } from 'lucide-react'
import { Badge, Button, Skeleton } from '../../ui'
import type { AgentAction, AgentBrief, AgentRuntimeInfo } from '../../services/agentApi'
import { formatNumber, formatStamp } from '../../lib/dates'
import { isActiveJob, jobId, jobStatus, kernelActionExecution, kernelActions, kernelUsesRulesFallback, logTone } from './agentModel'
import s from './agent.module.css'

/*
 * Developer view of the agent: what it perceives, today's kernel budget, the
 * job queue with replay/cancel/resume, and the live kernel trace.
 */

type Job = Record<string, unknown>
const num = (v: unknown) => Number(v ?? 0)
const fmt = (v: unknown) => formatNumber(num(v))

export function AgentRuntime({
  context,
  runtime,
  loading,
  agentLoading,
  kernelLoading,
  activeKernelJobId,
  trace,
  kernelActionLoading,
  onRunAgent,
  onRunKernel,
  onCancel,
  onWatch,
  onPrepareAction,
}: {
  context: AgentBrief['context'] | undefined
  runtime: AgentRuntimeInfo | null | undefined
  loading: boolean
  agentLoading: string | null
  kernelLoading: string | null
  activeKernelJobId: string | null
  trace: { jobId: string; logs: Job[] } | null
  kernelActionLoading: string | null
  onRunAgent: (name: 'study_plan' | 'review' | 'chat') => void
  onRunKernel: (resumeFromJobId?: string) => void
  onCancel: (jobId: string) => void
  onWatch: (jobId: string) => void
  onPrepareAction: (jobId: string, action: AgentAction) => void
}) {
  const tasks = context?.tasks ?? {}
  const review = context?.review ?? {}
  const learning = context?.learning ?? {}
  const memory = context?.memory ?? {}
  const budget = runtime?.kernel_daily_budget

  return (
    <section className={`${s.panel} ${s.debug}`} aria-labelledby="agent-debug">
      <div className={s.panelHead}>
        <h2 id="agent-debug" className={s.panelTitle}>
          <Bug aria-hidden />
          调试 · Agent 感知与运行
        </h2>
        <Badge tone={runtime?.status === 'running' ? 'ink' : 'neutral'}>{runtime?.status || 'idle'}</Badge>
      </div>

      {loading ? (
        <div className={s.panelBody}>
          <Skeleton height={120} radius={8} />
        </div>
      ) : (
        <div className={s.panelBody}>
          <p className={s.colTitle}>感知上下文</p>
          <dl className={s.contextGrid}>
            <dt>今日任务</dt>
            <dd>{String(tasks.today_task_count ?? 0)}</dd>
            <dt>过期任务</dt>
            <dd>{String(tasks.overdue_task_count ?? 0)}</dd>
            <dt>到期复习</dt>
            <dd>{String(review.due_review_count ?? 0)}</dd>
            <dt>今日学习</dt>
            <dd>{String(learning.today_minutes ?? 0)} 分钟</dd>
            <dt>长期记忆</dt>
            <dd>{String(memory.active_memory_count ?? 0)}</dd>
            <dt>走神率</dt>
            <dd>{Math.round(num(learning.recent_distracted_rate) * 100)}%</dd>
          </dl>

          {budget && (
            <>
              <p className={s.colTitle}>今日 Kernel 预算（UTC）</p>
              <div className={s.chips}>
                <Badge tone={budget.remaining_model_calls <= 0 ? 'warning' : 'neutral'}>
                  调用 {budget.model_calls}/{budget.model_call_limit}
                </Badge>
                <Badge tone={budget.remaining_estimated_tokens <= 0 ? 'warning' : 'neutral'}>
                  估算 Token {fmt(budget.estimated_tokens)}/{fmt(budget.estimated_token_limit)}
                </Badge>
                {Boolean(budget.actual_usage_calls) && <Badge tone="ink">供应商 Token {fmt(budget.actual_tokens)}</Badge>}
                {Boolean(budget.configured_cost_usd) && <Badge tone="success">配置单价参考成本 ${num(budget.configured_cost_usd).toFixed(6)}</Badge>}
              </div>
            </>
          )}

          <div className={s.rowActions}>
            {(runtime?.agents ?? []).map(agent => (
              <Button
                key={agent.name}
                size="sm"
                variant="ghost"
                title={agent.description}
                loading={agentLoading === agent.name}
                onClick={() => onRunAgent(agent.name as 'study_plan' | 'review' | 'chat')}
              >
                触发 {agent.display_name}
              </Button>
            ))}
            <Button size="sm" icon={<Play />} loading={kernelLoading === 'new'} disabled={Boolean(activeKernelJobId)} onClick={() => onRunKernel()}>
              运行证据型 AgentKernel
            </Button>
            {activeKernelJobId && (
              <Button size="sm" variant="danger" icon={<Square />} onClick={() => onCancel(activeKernelJobId)}>
                取消当前运行
              </Button>
            )}
          </div>

          {trace && (
            <div className={s.trace}>
              <p className={s.colTitle}>
                <Radio aria-hidden />
                AgentKernel 实时步骤 / 持久回放 <code>{trace.jobId.slice(0, 12)}</code>
              </p>
              {trace.logs.length === 0 ? (
                <p className={s.meta}>任务已连接，等待第一个持久化步骤…</p>
              ) : (
                <ol className={s.logList}>
                  {trace.logs.map((log, i) => {
                    const step = log.metadata && typeof log.metadata === 'object' ? ((log.metadata as Record<string, unknown>).step as Record<string, unknown> | undefined) ?? {} : {}
                    return (
                      <li key={String(log.id ?? i)}>
                        <span className={s.chips}>
                          <Badge tone={logTone(log.status)}>{String(log.status || '—')}</Badge>
                          {Boolean(step.tool) && <Badge variant="outline">{String(step.tool)}</Badge>}
                          <span className={s.meta}>{formatStamp(String(log.created_at || ''))}</span>
                        </span>
                        <span>{String(log.message || '')}</span>
                        {Boolean(step.observation_preview) && <span className={s.meta}>证据摘要：{String(step.observation_preview)}</span>}
                      </li>
                    )
                  })}
                </ol>
              )}
            </div>
          )}

          <div className={s.debugCols}>
            <div>
              <p className={s.colTitle}>任务队列</p>
              {(runtime?.task_queue ?? []).length === 0 ? (
                <p className={s.meta}>暂无任务</p>
              ) : (
                <ul className={s.logList}>
                  {(runtime?.task_queue ?? []).map((job, i) => (
                    <QueueJob
                      key={jobId(job) || i}
                      job={job}
                      kernelLoading={kernelLoading}
                      kernelActionLoading={kernelActionLoading}
                      onRunKernel={onRunKernel}
                      onCancel={onCancel}
                      onWatch={onWatch}
                      onPrepareAction={onPrepareAction}
                    />
                  ))}
                </ul>
              )}
            </div>
            <div>
              <p className={s.colTitle}>执行日志</p>
              {(runtime?.execution_logs ?? []).length === 0 ? (
                <p className={s.meta}>暂无日志</p>
              ) : (
                <ul className={s.logList}>
                  {(runtime?.execution_logs ?? []).map((log, i) => (
                    <li key={String(log.id ?? i)}>
                      <span className={s.chips}>
                        <Badge variant="outline">{String(log.agent || '—')}</Badge>
                        <Badge tone={logTone(log.status)}>{String(log.status || '—')}</Badge>
                        <span className={s.meta}>{formatStamp(String(log.created_at || ''))}</span>
                      </span>
                      <span>{String(log.message || '')}</span>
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

function QueueJob({
  job,
  kernelLoading,
  kernelActionLoading,
  onRunKernel,
  onCancel,
  onWatch,
  onPrepareAction,
}: {
  job: Job
  kernelLoading: string | null
  kernelActionLoading: string | null
  onRunKernel: (resumeFromJobId?: string) => void
  onCancel: (jobId: string) => void
  onWatch: (jobId: string) => void
  onPrepareAction: (jobId: string, action: AgentAction) => void
}) {
  const id = jobId(job)
  const status = jobStatus(job)
  const kernel = job.agent === 'kernel'
  const active = isActiveJob(job)
  const fallback = kernelUsesRulesFallback(job)
  const actions = kernel && (status === 'completed' || fallback) ? kernelActions(job) : []
  return (
    <li>
      <span className={s.chips}>
        <Badge variant="outline">{String(job.agent || '—')}</Badge>
        <Badge tone={status === 'failed' ? 'danger' : status === 'completed' ? 'success' : 'ink'}>{status || '—'}</Badge>
        {Boolean(job.task) && <span className={s.meta}>{String(job.task)}</span>}
        {job.recoverable === true && <Badge tone="warning">checkpoint 已保存</Badge>}
      </span>
      {Boolean(job.summary) && <span>{String(job.summary)}</span>}
      {kernel && (
        <span className={s.rowActions}>
          <Button size="sm" variant="ghost" onClick={() => onWatch(id)}>
            {active ? '跟踪' : '回放'}
          </Button>
          {active && (
            <Button size="sm" variant="danger" onClick={() => onCancel(id)}>
              取消
            </Button>
          )}
          {(status === 'failed' || status === 'cancelled') && (
            <Button size="sm" variant="ghost" icon={<RotateCcw />} loading={kernelLoading === id} onClick={() => onRunKernel(id)}>
              {job.recoverable === true ? `从 step ${Number(job.checkpoint_step || 0)} 继续` : '重新运行'}
            </Button>
          )}
        </span>
      )}
      {actions.length > 0 && (
        <div className={s.kernelActions}>
          <p className={s.meta}>{fallback ? '规则降级建议（可先执行，也可稍后继续 Kernel）' : 'Kernel 建议（确认后才会写入任务）'}</p>
          {actions.map(action => {
            const execution = kernelActionExecution(job, action.id)
            return (
              <div key={action.id} className={s.kernelAction}>
                <span className={s.stepText}>
                  <span>{action.title}</span>
                  <span className={s.meta}>{action.reason}</span>
                </span>
                <Button
                  size="sm"
                  variant="soft"
                  disabled={Boolean(execution)}
                  loading={kernelActionLoading === `${id}:${action.id}`}
                  onClick={() => onPrepareAction(id, action)}
                >
                  {execution ? (execution.status === 'created' ? '已创建任务' : '已确认') : '准备行动'}
                </Button>
              </div>
            )
          })}
        </div>
      )}
    </li>
  )
}
