import { ArrowRight, CalendarCheck, ChevronDown, Copy, RefreshCw } from 'lucide-react'
import { Badge, Button, IconButton, Notice, Skeleton, Switch, toast } from '../../ui'
import type { AgentProactiveRuntimeStatus, WeeklyLearningReport } from '../../services/agentApi'
import type { CoachExperimentReport, NorthStarMetricsReport } from '../../services/analyticsApi'
import { formatStamp } from '../../lib/dates'
import { SOURCE_KIND } from './agentModel'
import s from './agent.module.css'

/* ---------------- 本周复盘 ---------------- */

/** A read-only weekly review with navigation-only next steps. */
export function WeeklyReport({
  report,
  loading,
  onGenerate,
  onNavigate,
}: {
  report: WeeklyLearningReport | null | undefined
  loading: boolean
  onGenerate: () => void
  onNavigate: (route: string) => void
}) {
  const copy = async () => {
    if (!report?.consolidation.markdown) return
    try {
      if (!navigator.clipboard) throw new Error('clipboard_unavailable')
      await navigator.clipboard.writeText(report.consolidation.markdown)
      toast.success('知识巩固草案已复制')
    } catch {
      toast.error('无法访问剪贴板，请检查浏览器权限')
    }
  }

  return (
    <section className={s.panel} aria-labelledby="agent-weekly">
      <div className={s.panelHead}>
        <h2 id="agent-weekly" className={s.panelTitle}>
          <CalendarCheck aria-hidden />
          本周复盘
        </h2>
        <Button size="sm" variant="ghost" icon={<RefreshCw />} loading={loading} onClick={onGenerate} className={s.pushEnd}>
          {report ? '重新生成' : '生成复盘'}
        </Button>
      </div>
      {!report ? (
        <p className={s.panelLead}>
          {loading ? '正在整理本周的学习记录…' : '用你自己的学习记录整理本周重点，并只给出最多三个可选下一步。不会自动修改计划或创建任务。'}
        </p>
      ) : (
        <div className={s.panelBody}>
          <p className={s.headline}>{report.headline}</p>
          <div className={s.weekCols}>
            <div>
              <p className={s.colTitle}>做得不错</p>
              <ul className={s.bullets}>
                {report.wins.map(w => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </div>
            <div>
              <p className={s.colTitle}>值得留意</p>
              {report.attention.length === 0 ? (
                <p className={s.meta}>目前没有需要紧急处理的积压。</p>
              ) : (
                <ul className={s.bullets}>
                  {report.attention.map(a => (
                    <li key={a}>{a}</li>
                  ))}
                </ul>
              )}
            </div>
            <div>
              <p className={s.colTitle}>下周先做什么</p>
              <ul className={s.steps}>
                {report.next_steps.map(st => (
                  <li key={st.title}>
                    <span className={s.stepText}>
                      <span>{st.title}</span>
                      <span className={s.meta}>
                        {st.estimated_minutes} 分钟 · {st.reason}
                      </span>
                    </span>
                    <IconButton label={`去做：${st.title}`} size="sm" onClick={() => onNavigate(st.route)}>
                      <ArrowRight />
                    </IconButton>
                  </li>
                ))}
              </ul>
            </div>
          </div>

          <div className={s.consolidation}>
            <div className={s.consolidationHead}>
              <div>
                <p className={s.rowTitle}>
                  知识巩固草案 <Badge>{report.consolidation.source_counts.total} 条来源</Badge>
                  {report.consolidation.write_policy.imported_source_count > 0 && <Badge tone="warning">Obsidian 只读</Badge>}
                </p>
                <p className={s.meta}>
                  {report.consolidation.week_start} 至 {report.consolidation.week_end_exclusive}（不含结束日）· {report.time_zone}
                </p>
              </div>
              <Button size="sm" icon={<Copy />} onClick={() => void copy()}>
                复制 Markdown
              </Button>
            </div>
            {report.consolidation.sources.length === 0 ? (
              <p className={s.meta}>本周暂未扫描到笔记、已完成复习或错题线索。</p>
            ) : (
              <ul className={s.sources}>
                {report.consolidation.sources.slice(0, 3).map(src => (
                  <li key={src.source_ref}>
                    <span className={s.sourceChip}>
                      <b>{SOURCE_KIND[src.kind]}</b>
                      {src.title}
                    </span>
                    {src.ownership !== 'mnemox' && (
                      <span className={s.warnText}>{src.ownership === 'obsidian_conflict' ? '冲突来源，只读' : '导入来源，只读'}</span>
                    )}
                    {src.excerpt && <p className={s.excerpt}>{src.excerpt}</p>}
                  </li>
                ))}
              </ul>
            )}
            {report.consolidation.sources.length > 3 && <p className={s.meta}>另有 {report.consolidation.sources.length - 3} 条来源已写入可复制草案。</p>}
            {Object.values(report.consolidation.truncated).some(Boolean) && (
              <p className={s.warnText}>本周来源较多，草案已按类型各保留最近 {report.consolidation.source_limit_per_kind} 条。</p>
            )}
          </div>
          <p className={s.disclaimer}>{report.disclaimer}</p>
        </div>
      )}
    </section>
  )
}

/* ---------------- 学习行为反馈 ---------------- */

function Metric({ label, value, unit, foot }: { label: string; value: number | null | undefined; unit: string; foot: string }) {
  const has = value !== null && value !== undefined
  return (
    <div className={s.metric}>
      <span className={s.metricLabel}>{label}</span>
      <span className={s.metricValue}>
        {has ? value : '样本不足'}
        {has && <small>{unit}</small>}
      </span>
      <span className={s.meta}>{foot}</span>
    </div>
  )
}

export function BehaviourMetrics({
  report,
  experiment,
  open,
  onToggle,
  loading,
  onRefresh,
}: {
  report: NorthStarMetricsReport | null | undefined
  experiment: CoachExperimentReport | null | undefined
  open: boolean
  onToggle: (open: boolean) => void
  loading: boolean
  onRefresh: () => void
}) {
  const assigned = experiment?.variants.find(v => v.variant === experiment.assignment?.variant)
  const m = report?.metrics
  return (
    <section className={s.panel} aria-labelledby="agent-behaviour">
      <div className={s.panelHead}>
        <h2 id="agent-behaviour" className={s.panelTitle}>
          <button
            type="button"
            className={s.panelToggle}
            aria-expanded={open}
            aria-controls="agent-behaviour-body"
            onClick={() => onToggle(!open)}
          >
            <ChevronDown aria-hidden className={s.panelChevron} data-open={open ? 'true' : undefined} />
            学习行为反馈
          </button>
        </h2>
        <span className={s.panelMeta}>近 28 天</span>
        {open && (
          <IconButton label="刷新数据" size="sm" onClick={onRefresh}>
            <RefreshCw />
          </IconButton>
        )}
      </div>
      {!open ? (
        <p className={s.panelLead}>展开后加载行为趋势与实验指标。</p>
      ) : (
        <div id="agent-behaviour-body">
          {loading ? (
            <div className={s.panelBody} role="status" aria-live="polite">
              <p className={s.meta}>正在加载行为与实验指标…</p>
              <Skeleton height={96} radius={8} />
            </div>
          ) : !m ? (
            <p className={s.panelLead}>暂无足够的已记录学习事件。完成几次学习、复习或 Coach 行动后，这里会逐步出现趋势。</p>
          ) : (
            <div className={s.panelBody}>
              <div className={s.metrics}>
                <Metric
                  label="建议执行"
                  value={m.suggestion_execution_rate.value}
                  unit="%"
                  foot={`真实行为 ${m.suggestion_execution_rate.completed_by_domain_event_count ?? 0} · 手动确认 ${m.suggestion_execution_rate.completed_by_user_confirmation_count ?? 0}`}
                />
                <Metric label="中断后恢复" value={m.interruption_recovery_time.value} unit=" 分钟" foot={`尚未恢复 ${m.interruption_recovery_time.unrecovered_count ?? 0} 次`} />
                <Metric label="复习按时率" value={m.review_on_time_rate.value} unit="%" foot={`已成熟机会 ${m.review_on_time_rate.denominator ?? 0} 次`} />
                <Metric label="本周有效学习" value={m.weekly_effective_study_sessions.value ?? 0} unit=" 次" foot="至少 15 分钟才计入" />
              </div>
              <p className={s.disclaimer}>只统计已经过观察期的原始学习事件；它用于看趋势，不会把相关性当作 Coach 的因果效果。</p>
              {experiment?.enabled && (
                <div className={s.experiment}>
                  <div className={s.chips}>
                    <span className={s.rowTitle}>策略学习观察</span>
                    <Badge tone="ink">A/A</Badge>
                    <Badge>本账号分组 {experiment.assignment?.variant === 'control' ? 'A' : 'B'}</Badge>
                    <Badge>成熟曝光 {assigned?.mature_exposure_count ?? 0}</Badge>
                    <Badge>归因中 {assigned?.pending_attribution_count ?? 0}</Badge>
                  </div>
                  <p className={s.meta}>两组当前执行完全相同的 Coach 策略，只校验分桶和 7 天归因链路；不会自动调整建议。</p>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  )
}

/* ---------------- 主动复习检查 ---------------- */

/**
 * The deployment-wide scheduler state and the learner's opt-in sit together,
 * so a local-only session can't be mistaken for a running worker.
 */
export function ProactiveChecks({
  status,
  saving,
  onChange,
}: {
  status: AgentProactiveRuntimeStatus | null | undefined
  saving: boolean
  onChange: (enabled: boolean) => void
}) {
  const pref = status?.preference
  return (
    <section className={s.panel} aria-labelledby="agent-proactive">
      <div className={s.panelHead}>
        <h2 id="agent-proactive" className={s.panelTitle}>
          主动复习检查
        </h2>
        <span className={s.pushEnd}>
          <Switch checked={Boolean(pref?.proactive_enabled)} disabled={!status || saving} onCheckedChange={onChange} ariaLabel="开启或关闭后台复习检查" />
        </span>
      </div>
      {!status ? (
        <p className={s.panelLead}>正在读取主动检查状态…</p>
      ) : (
        <div className={s.panelBody} aria-live="polite">
          <div className={s.chips}>
            <Badge tone={pref?.proactive_enabled ? 'success' : 'neutral'}>{pref?.proactive_enabled ? '已同意检查' : '未开启'}</Badge>
            <Badge tone={status.scheduler.running ? 'ink' : 'neutral'} variant="outline">
              {status.scheduler.available ? (status.scheduler.running ? '后台检查器运行中' : '后台检查器未运行') : '当前模式仅页面内评估'}
            </Badge>
            <Badge variant="outline">{pref?.time_zone || 'UTC'}</Badge>
          </div>
          <p className={s.meta}>{status.scheduler.message}</p>
          {pref?.proactive_last_evaluated_at && <p className={s.meta}>最近评估：{formatStamp(pref.proactive_last_evaluated_at)}</p>}
          {pref?.proactive_enabled && pref.proactive_next_evaluate_at && <p className={s.meta}>下次最早评估：{formatStamp(pref.proactive_next_evaluate_at)}</p>}
          {Number(pref?.proactive_failure_count || 0) > 0 && (
            <Notice tone="warning" title="上一次后台检查未完成">
              系统已按退避时间安排重试；没有修改你的计划、任务或复习数据。
            </Notice>
          )}
        </div>
      )}
    </section>
  )
}
