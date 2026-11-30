import { useEffect, useRef, useState } from 'react'
import { History, Lightbulb, RefreshCw } from 'lucide-react'
import { Badge, Button, Dialog, Empty, IconButton, Skeleton } from '../../ui'
import { isSilentPrepNudge, type CoachFeedbackOutcome, type CoachNudge, type CoachNudgeReplay } from '../../services/coachApi'
import { CoachUnderstandingReview } from './CoachUnderstandingReview'
import { formatStamp } from '../../lib/dates'
import { NUDGE_STATUS, PRIORITY, attemptLabel, attemptTone, sourceKind, timelineLabel } from './agentModel'
import s from './agent.module.css'

/*
 * Coach suggestions, confirmation-first: accept → start → the real learning
 * event (or the learner) closes the loop. Each one can be replayed to see
 * what triggered it and what happened afterwards.
 */

function CoachNudgeRow({
  nudge: n,
  busy,
  onRun,
  onFeedback,
  onStart,
  onReplay,
  onVisible,
}: {
  nudge: CoachNudge
  busy: string | null
  onRun: (key: string, fn: () => Promise<unknown>) => Promise<void>
  onFeedback: (nudge: CoachNudge, outcome: CoachFeedbackOutcome) => Promise<boolean>
  onStart: (nudge: CoachNudge) => Promise<void>
  onReplay: (nudge: CoachNudge) => void
  onVisible?: (nudge: CoachNudge) => void | Promise<void>
}) {
  const rowRef = useRef<HTMLLIElement | null>(null)
  const latestNudge = useRef(n)
  latestNudge.current = n

  const st = NUDGE_STATUS[n.status] ?? { label: n.status, tone: 'neutral' as const }
  const silentPrep = isSilentPrepNudge(n)
  const open = n.status === 'pending' || n.status === 'shown'
  const shouldObserve = n.status === 'pending' && !silentPrep && Boolean(onVisible)
  const k = (a: string) => `${n.id}:${a}`

  useEffect(() => {
    if (!shouldObserve || !onVisible) return
    const node = rowRef.current
    if (!node) return

    let isIntersecting = false
    const isPageVisible = () => typeof document === 'undefined' || document.visibilityState === 'visible'
    const notifyIfVisible = () => {
      if (isIntersecting && isPageVisible()) {
        void onVisible(latestNudge.current)
      }
    }

    const onVisibilityChange = () => {
      notifyIfVisible()
    }
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibilityChange)
    }

    if (typeof IntersectionObserver === 'undefined') {
      isIntersecting = true
      notifyIfVisible()
      return () => {
        if (typeof document !== 'undefined') {
          document.removeEventListener('visibilitychange', onVisibilityChange)
        }
      }
    }

    const observer = new IntersectionObserver(
      entries => {
        let matched = false
        for (const entry of entries) {
          if (!entry.target || entry.target === node) {
            isIntersecting = entry.isIntersecting
            matched = true
          }
        }
        if (matched) notifyIfVisible()
      },
      { threshold: 0.1 },
    )
    observer.observe(node)

    return () => {
      observer.disconnect()
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', onVisibilityChange)
      }
    }
  }, [shouldObserve, n.id, onVisible])

  return (
    <li ref={rowRef} className={s.row} data-nudge-id={n.id}>
      <div className={s.rowHead}>
        <Badge tone={PRIORITY[n.priority]?.tone ?? 'neutral'}>{PRIORITY[n.priority]?.label ?? n.priority}</Badge>
        <Badge tone={st.tone} variant="outline">
          {st.label}
        </Badge>
        {silentPrep && <Badge tone="neutral">静默备课</Badge>}
        {n.action_attempt && <Badge tone={attemptTone(n.action_attempt.status)}>{attemptLabel(n.action_attempt.status)}</Badge>}
        {n.requires_confirmation && <Badge tone="warning">需要确认</Badge>}
        <span className={s.meta}>{n.skill_id}</span>
      </div>
      <p className={s.rowTitle}>{n.title}</p>
      <p className={s.rowBody}>{n.body}</p>
      {n.action_attempt?.outcome_source === 'domain_event' && (
        <p className={s.meta}>已关联真实学习事件：{n.action_attempt.linked_event_type || '已完成'}</p>
      )}
      {n.explainability?.reason && <p className={s.meta}>{n.explainability.reason}</p>}
      {(n.explainability?.sources ?? []).length > 0 && (
        <div className={s.chips}>
          {(n.explainability?.sources ?? []).slice(0, 4).map(src => (
            <span key={`${src.type}-${src.id}`} className={s.sourceChip}>
              <b>{sourceKind(src.type)}</b>
              {src.title || src.id}
            </span>
          ))}
        </div>
      )}
      <div className={s.rowActions}>
        {open && (
          <Button size="sm" variant="primary" loading={busy === k('accept')} onClick={() => void onRun(k('accept'), () => onFeedback(n, 'accepted'))}>
            采纳建议
          </Button>
        )}
        {(n.status === 'accepted' || n.status === 'started') && (
          <Button size="sm" variant="primary" loading={busy === k('start')} onClick={() => void onRun(k('start'), () => onStart(n))}>
            {n.suggested_action?.label || (n.status === 'started' ? '继续行动' : '开始行动')}
          </Button>
        )}
        {n.status === 'started' && (
          <>
            <Button size="sm" loading={busy === k('done')} onClick={() => void onRun(k('done'), () => onFeedback(n, 'completed'))}>
              确认已完成
            </Button>
            <Button size="sm" variant="ghost" loading={busy === k('abandon')} onClick={() => void onRun(k('abandon'), () => onFeedback(n, 'abandoned'))}>
              不继续了
            </Button>
          </>
        )}
        {(open || n.status === 'accepted') && (
          <>
            <Button size="sm" variant="ghost" loading={busy === k('later')} onClick={() => void onRun(k('later'), () => onFeedback(n, 'later'))}>
              稍后提醒
            </Button>
            {!silentPrep && (
              <Button size="sm" variant="ghost" loading={busy === k('noisy')} onClick={() => void onRun(k('noisy'), () => onFeedback(n, 'too_disruptive'))}>
                太打扰
              </Button>
            )}
          </>
        )}
        <Button size="sm" variant="ghost" icon={<History />} className={s.pushEnd} onClick={() => onReplay(n)}>
          回放
        </Button>
      </div>
    </li>
  )
}

export function CoachNudges({
  nudges,
  loading,
  onRefresh,
  onFeedback,
  onStart,
  onReplay,
  onVisible,
}: {
  nudges: CoachNudge[]
  loading: boolean
  onRefresh: () => void
  onFeedback: (nudge: CoachNudge, outcome: CoachFeedbackOutcome) => Promise<boolean>
  onStart: (nudge: CoachNudge) => Promise<void>
  onReplay: (nudge: CoachNudge) => void
  onVisible?: (nudge: CoachNudge) => void | Promise<void>
}) {
  const [busy, setBusy] = useState<string | null>(null)
  const shown = nudges.filter(n => n.status !== 'dismissed')

  const run = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key)
    try {
      await fn()
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className={s.panel} aria-labelledby="agent-nudges">
      <div className={s.panelHead}>
        <h2 id="agent-nudges" className={s.panelTitle}>
          <Lightbulb aria-hidden />
          Coach 建议
        </h2>
        <IconButton label="刷新建议" size="sm" className={s.pushEnd} onClick={onRefresh}>
          <RefreshCw />
        </IconButton>
      </div>
      {loading ? (
        <div className={s.panelBody}>
          <Skeleton height={72} radius={10} />
        </div>
      ) : shown.length === 0 ? (
        <Empty align="start" className={s.panelEmpty} icon={<Lightbulb />} title="暂时没有建议" body="出现复习积压、番茄钟中断或学习卡住时，Coach 会在这里给一个小的下一步。" />
      ) : (
        <ul className={s.rows}>
          {shown.map(n => (
            <CoachNudgeRow
              key={n.id}
              nudge={n}
              busy={busy}
              onRun={run}
              onFeedback={onFeedback}
              onStart={onStart}
              onReplay={onReplay}
              onVisible={onVisible}
            />
          ))}
        </ul>
      )}
    </section>
  )
}

export function ReplayDialog({ replay, loading, onClose }: { replay: CoachNudgeReplay | null; loading: boolean; onClose: () => void }) {
  return (
    <Dialog
      open={Boolean(replay) || loading}
      onOpenChange={v => !v && onClose()}
      title="Coach 行动回放"
      description={replay?.nudge.title || undefined}
      width={30}
      footer={<Button onClick={onClose}>关闭</Button>}
    >
      {loading || !replay ? (
        <div className={s.stack}>
          <Skeleton height={16} width="70%" />
          <Skeleton height={16} width="50%" />
          <Skeleton height={64} radius={8} />
        </div>
      ) : (
        <div className={s.stack}>
          <dl className={s.facts}>
            {replay.nudge.explainability?.reason && (
              <>
                <dt>触发依据</dt>
                <dd>{replay.nudge.explainability.reason}</dd>
              </>
            )}
            <dt>建议动作</dt>
            <dd>{replay.nudge.suggested_action?.label || replay.nudge.route || '查看建议'}</dd>
            <dt>触发事件</dt>
            <dd>{replay.trigger_event_id || '手动或页面内触发'}</dd>
          </dl>
          {(replay.attempts ?? []).map(a => (
            <div key={a.id} className={s.chips}>
              <Badge tone={attemptTone(a.status)}>{attemptLabel(a.status)}</Badge>
              <span className={s.meta}>{a.outcome_source === 'domain_event' ? `真实学习事件：${a.linked_event_type || '—'}` : '等待或用户确认'}</span>
            </div>
          ))}
          {replay.understanding && <CoachUnderstandingReview understanding={replay.understanding} />}
          {replay.timeline.length === 0 ? (
            <p className={s.meta}>这条建议尚未产生更多行为事件。</p>
          ) : (
            <ol className={s.timeline}>
              {replay.timeline.map(e => (
                <li key={e.id}>
                  <span>{timelineLabel(e.event_type)}</span>
                  <span className={s.meta}>{e.timestamp ? formatStamp(e.timestamp) : '时间待记录'}</span>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
    </Dialog>
  )
}
