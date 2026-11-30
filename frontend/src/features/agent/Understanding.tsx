import { useState } from 'react'
import { Ban, Check, ChevronDown, Lock, MoreHorizontal, RefreshCw, UserRound } from 'lucide-react'
import { Badge, Button, Confirm, Empty, IconButton, Menu, Skeleton, type MenuEntry } from '../../ui'
import type {
  AgentCoreProfile,
  AgentMemoryCandidate,
  AgentPersonalization,
  AgentPersonalizationItem,
  AgentProfileControlLog,
} from '../../services/agentApi'
import { formatStamp } from '../../lib/dates'
import { PROFILE_OPERATIONS, coreProfileLines, parseEvidence, percent, type ProfileOperation } from './agentModel'
import s from './agent.module.css'

/* ---------------- 我对你的了解 ---------------- */

function ProfileItem({ item, onOperate }: { item: AgentPersonalizationItem; onOperate: (op: ProfileOperation) => void }) {
  const ops: ProfileOperation[] = [item.locked ? 'unlock' : 'lock', 'inaccurate', 'ignore', ...(item.ignored || item.inaccurate ? (['restore'] as const) : [])]
  const items: MenuEntry[] = ops.map(op => ({
    key: op,
    label: PROFILE_OPERATIONS[op].label,
    tone: op === 'ignore' ? 'danger' : undefined,
    onSelect: () => onOperate(op),
  }))
  return (
    <li className={s.profileItem} data-muted={item.ignored || item.inaccurate || undefined}>
      <div className={s.profileText}>
        <span>{item.text}</span>
        <span className={s.chips}>
          {item.source && <Badge variant="outline">{item.source}</Badge>}
          {item.locked && (
            <Badge tone="warning" icon={<Lock />}>
              已锁定
            </Badge>
          )}
          {item.inaccurate && <Badge tone="danger">不准确</Badge>}
          {item.ignored && <Badge>已忽略</Badge>}
          {item.confidence != null && <span className={s.meta}>置信度 {percent(item.confidence)}</span>}
        </span>
      </div>
      <Menu
        items={items}
        minWidth={168}
        trigger={
          <IconButton label="调整这条理解" size="sm">
            <MoreHorizontal />
          </IconButton>
        }
      />
    </li>
  )
}

export function Personalization({
  data,
  runtimeLogs,
  runtimeLogsLoading = false,
  runtimeLogsLoaded = true,
  loading,
  onHistoryToggle,
  onOperate,
}: {
  data: AgentPersonalization | undefined
  runtimeLogs: AgentProfileControlLog[] | undefined
  runtimeLogsLoading?: boolean
  runtimeLogsLoaded?: boolean
  loading: boolean
  onHistoryToggle?: (open: boolean) => void
  onOperate: (item: AgentPersonalizationItem, op: ProfileOperation) => Promise<void>
}) {
  const [pending, setPending] = useState<{ item: AgentPersonalizationItem; op: ProfileOperation } | null>(null)
  const stats = data?.feedback_stats
  const hasLogsData = data?.profile_control_logs !== undefined || runtimeLogs !== undefined
  const logs = data?.profile_control_logs ?? runtimeLogs ?? []

  const list = (items: AgentPersonalizationItem[] | undefined, empty: string) =>
    (items ?? []).length === 0 ? (
      <p className={s.meta}>{empty}</p>
    ) : (
      <ul className={s.profileList}>
        {(items ?? []).map(item => (
          <ProfileItem key={item.id} item={item} onOperate={op => setPending({ item, op })} />
        ))}
      </ul>
    )

  return (
    <section className={s.panel} aria-labelledby="agent-profile">
      <div className={s.panelHead}>
        <h2 id="agent-profile" className={s.panelTitle}>
          <UserRound aria-hidden />
          我对你的了解
        </h2>
        {stats && (
          <span className={s.panelMeta}>
            有帮助 {stats.accepted ?? 0} · 稍后/无用 {stats.rejected_or_delayed ?? 0}
            {stats.accepted_rate != null && ` · 接受率 ${percent(stats.accepted_rate)}`}
          </span>
        )}
      </div>
      {loading ? (
        <div className={s.panelBody}>
          <Skeleton height={80} radius={8} />
        </div>
      ) : (
        <div className={s.panelBody}>
          <p className={s.colTitle}>画像摘要</p>
          {list(data?.summary_items, '暂无足够画像。继续使用任务、复习、错题和反馈后，Agent 会逐步了解你的学习节奏。')}
          <p className={s.colTitle}>最近学到的偏好</p>
          {list(data?.preference_items, '暂无可控偏好。')}

          {(data?.feedback_impacts ?? []).length > 0 && (
            <>
              <p className={s.colTitle}>最近反馈的影响</p>
              <div className={s.chips}>
                {data?.feedback_impacts?.map(impact => (
                  <Badge key={`${impact.dimension}-${impact.key}`} tone={impact.effect === 'deprioritize' ? 'warning' : 'success'}>
                    {impact.message}
                  </Badge>
                ))}
              </div>
            </>
          )}

          <details className={s.disclosure}>
            <summary>
              <ChevronDown aria-hidden />
              最近的反馈 · {(data?.recent_feedback ?? []).length}
            </summary>
            {(data?.recent_feedback ?? []).length === 0 ? (
              <p className={s.meta}>暂无反馈记录。你可以对每条建议点“有帮助”或选择稍后/无用的原因。</p>
            ) : (
              <ul className={s.logList}>
                {data?.recent_feedback?.map((f, i) => (
                  <li key={`${f.action_id}-${f.recorded_at ?? i}`}>
                    <span className={s.chips}>
                      <Badge>{f.outcome_label || f.outcome || '—'}</Badge>
                      {f.action_type && <Badge variant="outline">{f.action_type}</Badge>}
                      {f.topic && <Badge tone="ink">{f.topic}</Badge>}
                      {f.reason_label && <Badge tone="warning">原因：{f.reason_label}</Badge>}
                      <span className={s.meta}>{f.action_id}</span>
                    </span>
                    {f.source_signal && <span className={s.meta}>影响来源：{f.source_signal}</span>}
                    {f.notes && <span>{f.notes}</span>}
                  </li>
                ))}
              </ul>
            )}
          </details>

          <details className={s.disclosure} onToggle={e => onHistoryToggle?.(e.currentTarget.open)}>
            <summary>
              <ChevronDown aria-hidden />
              {hasLogsData ? <>画像修正记录 · {logs.length}</> : '画像修正记录'}
            </summary>
            {runtimeLogsLoading ? (
              <p className={s.meta} role="status" aria-live="polite">
                正在加载画像修正记录…
              </p>
            ) : !hasLogsData && !runtimeLogsLoaded ? (
              <p className={s.meta}>展开后加载画像修正记录。</p>
            ) : logs.length === 0 ? (
              <p className={s.meta}>暂无画像修正记录。你标记“不准确 / 不再使用 / 锁定”后会显示在这里。</p>
            ) : (
              <ul className={s.logList}>
                {logs.map(log => (
                  <li key={log.id}>
                    <span className={s.chips}>
                      <Badge tone="ink">{log.operation_label || log.operation || log.status || '—'}</Badge>
                      {log.created_at && <span className={s.meta}>{formatStamp(log.created_at)}</span>}
                    </span>
                    <span>{log.item_text || log.message || '已记录你的画像修正，后续建议会参考。'}</span>
                  </li>
                ))}
              </ul>
            )}
          </details>
        </div>
      )}

      <Confirm
        open={pending !== null}
        onOpenChange={v => !v && setPending(null)}
        title={pending ? PROFILE_OPERATIONS[pending.op].title : ''}
        description="这只会影响 Agent 如何理解你和排序建议，可随时恢复。"
        tone={pending?.op === 'ignore' || pending?.op === 'inaccurate' ? 'danger' : 'default'}
        confirmLabel={pending ? PROFILE_OPERATIONS[pending.op].label : '确认'}
        onConfirm={async () => {
          if (pending) await onOperate(pending.item, pending.op)
        }}
      >
        {pending && <p className={s.quote}>{pending.item.text}</p>}
      </Confirm>
    </section>
  )
}

/* ---------------- 长期记忆审核 ---------------- */

export function MemoryReview({
  candidates,
  coreProfile,
  open,
  onToggle,
  loaded,
  loading,
  busy,
  onRun,
  onConfirm,
  onIgnore,
}: {
  candidates: AgentMemoryCandidate[]
  coreProfile: AgentCoreProfile | null | undefined
  open: boolean
  onToggle: (open: boolean) => void
  loaded: boolean
  loading: boolean
  busy: number | 'run' | null
  onRun: () => void
  onConfirm: (c: AgentMemoryCandidate, lock: boolean) => void
  onIgnore: (c: AgentMemoryCandidate, reason: 'ignored' | 'inaccurate') => Promise<void>
}) {
  const [pending, setPending] = useState<{ c: AgentMemoryCandidate; reason: 'ignored' | 'inaccurate' } | null>(null)
  const lines = coreProfileLines(coreProfile)

  return (
    <section className={s.panel} aria-labelledby="agent-memory">
      <div className={s.panelHead}>
        <h2 id="agent-memory" className={s.panelTitle}>
          <button
            type="button"
            className={s.panelToggle}
            aria-expanded={open}
            aria-controls="agent-memory-body"
            onClick={() => onToggle(!open)}
          >
            <ChevronDown aria-hidden className={s.panelChevron} data-open={open ? 'true' : undefined} />
            长期记忆审核
          </button>
        </h2>
        {loaded && <Badge tone={candidates.length ? 'warning' : 'success'}>待确认 {candidates.length}</Badge>}
        {open && (
          <Button size="sm" variant="ghost" icon={<RefreshCw />} loading={busy === 'run'} onClick={onRun} className={s.pushEnd}>
            运行学习
          </Button>
        )}
      </div>
      {!open ? (
        <p className={s.panelLead}>展开后加载核心画像与待确认的长期记忆。</p>
      ) : (
        <div id="agent-memory-body">
          {loading ? (
            <div className={s.panelBody} role="status" aria-live="polite">
              <p className={s.meta}>正在加载长期记忆…</p>
              <Skeleton height={96} radius={8} />
            </div>
          ) : (
            <div className={s.panelBody}>
              <div className={s.core}>
                <div>
                  <p className={s.colTitle}>核心画像</p>
                  <p className={s.meta}>{coreProfile ? `更新于 ${formatStamp(coreProfile.updated_at)}` : '暂无核心画像'}</p>
                  <p className={s.meta}>只汇总高置信的长期信号，不包含原始笔记正文或敏感材料。</p>
                </div>
                {lines.length > 0 ? (
                  <div className={s.chips}>
                    {lines.slice(0, 8).map(line => (
                      <span key={line} className={s.coreLine}>
                        {line}
                      </span>
                    ))}
                  </div>
                ) : (
                  <p className={s.meta}>继续学习、反馈和整理笔记后会生成核心画像。</p>
                )}
              </div>

              {candidates.length === 0 ? (
                <Empty align="start" icon={<Check />} title="没有待确认的记忆" body="低风险的聚合记忆会自动提交；敏感或主观推断会在这里等你确认。" />
              ) : (
                <ul className={s.rows}>
                  {candidates.map(c => {
                    const evidence = parseEvidence(c.evidence)
                    const isBusy = busy === c.id
                    return (
                      <li key={c.id} className={s.row}>
                        <p className={s.rowTitle}>{c.memory_value}</p>
                        <div className={s.chips}>
                          <Badge tone="ink">{c.category || 'memory'}</Badge>
                          {c.memory_type && <Badge variant="outline">{c.memory_type}</Badge>}
                          <span className={s.meta}>置信度 {percent(c.confidence)}</span>
                          {c.source_type && (
                            <span className={s.meta}>
                              来源 {c.source_type}
                              {c.source_id ? ` #${c.source_id}` : ''}
                            </span>
                          )}
                          {c.expires_at && <span className={s.meta}>有效期至 {formatStamp(c.expires_at)}</span>}
                        </div>
                        {evidence.length > 0 && (
                          <div className={s.chips}>
                            {evidence.slice(0, 4).map(e => (
                              <span key={e} className={s.evidenceChip}>
                                {e}
                              </span>
                            ))}
                          </div>
                        )}
                        <div className={s.rowActions}>
                          <Button size="sm" variant="primary" icon={<Check />} loading={isBusy} disabled={busy !== null && !isBusy} onClick={() => onConfirm(c, false)}>
                            确认
                          </Button>
                          <Button size="sm" icon={<Lock />} disabled={busy !== null} onClick={() => onConfirm(c, true)}>
                            确认并锁定
                          </Button>
                          <Button size="sm" variant="ghost" icon={<Ban />} disabled={busy !== null} onClick={() => setPending({ c, reason: 'inaccurate' })}>
                            不准确
                          </Button>
                          <Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => setPending({ c, reason: 'ignored' })}>
                            忽略
                          </Button>
                        </div>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>
          )}
        </div>
      )}

      <Confirm
        open={pending !== null}
        onOpenChange={v => !v && setPending(null)}
        title={pending?.reason === 'inaccurate' ? '把这条候选记忆标记为不准确？' : '忽略这条候选记忆？'}
        description={pending?.reason === 'inaccurate' ? 'Agent 不会把它加入长期记忆。' : '它会从待确认列表移除，不影响其他记忆。'}
        tone={pending?.reason === 'inaccurate' ? 'danger' : 'default'}
        confirmLabel={pending?.reason === 'inaccurate' ? '标记' : '忽略'}
        onConfirm={async () => {
          if (pending) await onIgnore(pending.c, pending.reason)
        }}
      >
        {pending && <p className={s.quote}>{pending.c.memory_value}</p>}
      </Confirm>
    </section>
  )
}
