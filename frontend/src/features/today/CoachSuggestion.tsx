import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { Bot, Ellipsis } from 'lucide-react'
import { Button, Dialog, toast } from '../../ui'
import { tr } from '../../i18n'
import { localDay, parseServerTime, toLocalDay } from '../../lib/dates'
import { useAuthStore } from '../../stores/authStore'
import { useShell } from '../../app/shell/shellStore'
import { coachNudgeRoute, routeWithCoachAttempt, safeInternalRoute } from '../../app/coachRoutes'
import {
  isSilentPrepNudge, listCoachNudges, markCoachNudgeShown,
  recordCoachNudgeFeedback, startCoachNudgeAction,
  getCoachNudgeDraft, confirmCoachNudgeDraft, getCoachPersonas,
  type CoachFeedbackOutcome, type CoachNudge,
} from '../../services/coachApi'
import s from './coachSuggestion.module.css'

/** Only unhandled user-facing proactive suggestions from the user's current local day. */
export function todayCoachSuggestion(rows: CoachNudge[] | null, today = localDay(), now = new Date()): CoachNudge | null {
  return (rows ?? []).find(item => {
    if (item.status !== 'pending' && item.status !== 'shown') return false
    if (isSilentPrepNudge(item)) return false
    const proactive = item.explainability?.proactive
    if (!proactive || !item.created_at) return false
    if (toLocalDay(item.created_at) !== today) return false
    const expires = parseServerTime(item.expires_at)
    return !item.expires_at || (expires !== null && expires > now)
  }) ?? null
}

function evidenceLabel(value: string | number): string {
  const [kind, id] = String(value).split(':')
  const names: Record<string, string> = {
    goal: '目标', task: '任务', evaluation: '评估记录', chapter_quiz: '章节小测', concept: '知识点',
    review_due_count: '到期复习', hypothesis: '学习经验', activity: '学习活动', event: '学习事件',
    memory: '学习记忆',
  }
  if (kind === 'review_due_count') return `${tr('到期复习')} ${id}`
  return names[kind] ? tr(names[kind]) : tr('学习依据')
}

const RESPONSES: Record<'later' | 'irrelevant' | 'too_disruptive', string> = {
  later: '好的，稍后再提醒你',
  irrelevant: '好的，14 天内不再提这个概念',
  too_disruptive: '已记录，之后会减少打扰',
}

export function CoachSuggestion() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const userId = useAuthStore(state => state.user?.id)
  const [busy, setBusy] = useState(false)
  const [menu, setMenu] = useState(false)
  const [draftPreview, setDraftPreview] = useState<{ nudgeId: string; draft: Record<string, any> } | null>(null)
  const [handled, setHandled] = useState<{ id: string; message: string } | null>(null)
  const list = useQuery({
    queryKey: ['today', 'coach-suggestion', userId],
    queryFn: () => listCoachNudges(undefined, 30),
    enabled: userId != null,
    staleTime: 20_000,
    refetchOnWindowFocus: true,
  })
  const nudge = todayCoachSuggestion(list.data ?? null)
  const personas = useQuery({
    queryKey: ['coach', 'personas', userId],
    queryFn: getCoachPersonas,
    enabled: userId != null && Boolean(nudge),
    staleTime: 60_000,
  })
  const persona = personas.data?.find(item => item.active)?.name
  const reportedShown = useRef(new Set<string>())
  useEffect(() => {
    if (!nudge || nudge.status !== 'pending' || handled || reportedShown.current.has(nudge.id)) return
    reportedShown.current.add(nudge.id)
    void markCoachNudgeShown(nudge.id).then(updated => {
      if (!updated) reportedShown.current.delete(nudge.id)
    })
  }, [nudge?.id, nudge?.status, handled])
  useEffect(() => {
    if (!handled) return
    const id = window.setTimeout(() => setHandled(null), 3000)
    return () => window.clearTimeout(id)
  }, [handled])

  if (!nudge && !handled) return null

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ['today', 'coach-suggestion', userId] })
    void qc.invalidateQueries({ queryKey: ['agent', 'nudges'] })
    void qc.invalidateQueries({ queryKey: ['notifications'] })
  }

  const feedback = async (outcome: 'later' | 'irrelevant' | 'too_disruptive') => {
    if (!nudge || busy) return
    setBusy(true)
    const result = await recordCoachNudgeFeedback(nudge.id, { outcome: outcome as CoachFeedbackOutcome })
    setBusy(false)
    if (!result) {
      toast.error(tr('暂时无法保存反馈，请重试'))
      return
    }
    setHandled({ id: nudge.id, message: RESPONSES[outcome] })
    setMenu(false)
    invalidate()
    if (outcome === 'too_disruptive') useShell.getState().openSettings('coach')
  }

  const start = async () => {
    if (!nudge || busy) return
    setBusy(true)
    if (nudge.requires_confirmation && nudge.draft) {
      const preview = await getCoachNudgeDraft(nudge.id)
      setBusy(false)
      if (!preview) {
        toast.error(tr('无法读取待确认方案，请重试'))
        return
      }
      setDraftPreview({ nudgeId: nudge.id, draft: preview.draft })
      return
    }
    const started = await startCoachNudgeAction(nudge.id)
    setBusy(false)
    if (!started) {
      toast.error(tr('建议暂时无法开始，请重试'))
      return
    }
    setHandled({ id: nudge.id, message: '已开始，完成后会记录你的学习进展' })
    invalidate()
    const route = coachNudgeRoute(nudge, started.nudge?.route)
    if (route) navigate(routeWithCoachAttempt(route, started.attempt, nudge.id))
  }

  const confirmDraft = async () => {
    if (!draftPreview || busy) return
    const id = draftPreview.nudgeId
    setBusy(true)
    const started = await startCoachNudgeAction(id)
    const confirmed = started && await confirmCoachNudgeDraft(id, started.attempt.id)
    setBusy(false)
    if (!confirmed?.ok) {
      toast.error(tr('确认失败，计划未修改，请重试'))
      return
    }
    setDraftPreview(null)
    setHandled({ id, message: '已按你的确认保存学习安排' })
    invalidate()
    void qc.invalidateQueries({ queryKey: ['today'] })
  }

  if (handled && (!nudge || handled.id === nudge.id)) {
    return <div className={s.confirmation} role="status">{tr(handled.message)}</div>
  }

  if (!nudge) return null
  const sourceList = nudge.explainability?.sources ?? []
  const checked = (nudge.explainability as { p2_verified_copy?: { evidence_ids?: Array<string | number> } } | null)
    ?.p2_verified_copy?.evidence_ids ?? []
  const visibleEvidence: Array<{ title?: string; route?: string; snippet?: string; type?: string }> =
    sourceList.length ? sourceList : checked.map(id => ({ title: evidenceLabel(id) }))
  const created = parseServerTime(nudge.created_at)
  const time = created?.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) ?? ''
  return (
    <>
    <section className={s.card} role="region" aria-label={tr('教练建议')}>
      <header className={s.heading}>
        <span className={s.coachLabel}><Bot size={16} aria-hidden="true" /> AI · {persona || tr('教练建议')}</span>
        <time dateTime={nudge.created_at ?? undefined}>{time}</time>
      </header>
      <p className={s.message}>{nudge.body || nudge.title}</p>
      {visibleEvidence.length > 0 && <div className={s.evidence} aria-label={tr('建议依据')}>
        <span className={s.evidenceLabel}>{tr('依据')}：</span>
        {visibleEvidence.slice(0, 4).map((source, index) => {
          const route = safeInternalRoute(source.route)
          const label = source.title || source.snippet || String(source.type || '学习记录')
          return route
            ? <button key={index} type="button" className={s.chip} onClick={() => navigate(route)}>{label}</button>
            : <span className={s.chip} key={index}>{label}</span>
        })}
      </div>}
      <div className={s.actions}>
        <Button size="sm" onClick={() => void start()} loading={busy}>
          {tr(
            nudge.requires_confirmation && nudge.draft
              ? '查看调整方案'
              : (nudge.suggested_action?.label || (nudge.suggested_action?.type === 'open_coach_prompt' ? '直接答一句' : '去练习')),
          )}
        </Button>
        <Button size="sm" variant="secondary" disabled={busy} onClick={() => void feedback('later')}>{tr('稍后')}</Button>
        <div className={s.menuWrap}>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => setMenu(v => !v)}
            aria-expanded={menu} aria-label={tr('更多反馈')}><Ellipsis size={18} /></Button>
          {menu && <div className={s.menu}>
            <button type="button" disabled={busy} onClick={() => void feedback('irrelevant')}>{tr('不相关')}</button>
            <button type="button" disabled={busy} onClick={() => void feedback('too_disruptive')}>{tr('太频繁了')}</button>
          </div>}
        </div>
      </div>
    </section>
    <Dialog open={Boolean(draftPreview)} onOpenChange={open => !open && !busy && setDraftPreview(null)}
      title={tr('确认学习安排')} description={tr('下列学习任务只有在你点击确认后才会保存。')}
      footer={<>
        <Button size="sm" variant="secondary" disabled={busy} onClick={() => setDraftPreview(null)}>{tr('取消')}</Button>
        <Button size="sm" loading={busy} onClick={() => void confirmDraft()}>{tr('确认保存')}</Button>
      </>}
    >
      <ul className={s.draftItems}>
        {(Array.isArray(draftPreview?.draft?.items) ? draftPreview.draft.items : []).slice(0, 5)
          .map((item: Record<string, any>, index: number) => (
            <li key={index}>{String(item.title || item.task_title || '学习任务')} · {String(item.planned_date || '')}</li>
          ))}
      </ul>
    </Dialog>
    </>
  )
}
