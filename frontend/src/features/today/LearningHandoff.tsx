import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { BookOpenCheck } from 'lucide-react'
import { Button, Dialog } from '../../ui'
import { tr, trf } from '../../i18n'
import { useAuthStore } from '../../stores/authStore'
import { ApiRequestError, getApiErrorMessage } from '../../services/apiClient'
import { listGoals } from '../../services/goalApi'
import { getHandoffDraft, latestHandoff, saveHandoff, type HandoffContent, type HandoffDraft, type HandoffEvidence, type SavedHandoff } from '../../services/learningHandoffApi'
import s from './handoff.module.css'

const refLabels: Record<HandoffEvidence['kind'], string> = {
  note: '笔记', anki_card: '记忆卡', concept: '知识点', task: '任务', evaluation: '评估',
  session: '学习会话', roadmap: '学习路线',
}
const lines = (text: string) => text.split('\n').map(value => value.trim()).filter(Boolean)

function References({ refs, onRemove }: { refs: HandoffEvidence[]; onRemove?: (ref: HandoffEvidence) => void }) {
  if (!refs.length) return null
  return <details className={s.references}>
    <summary>{trf('关联证据（{0}）', [refs.length])}</summary>
    <ul>{refs.map(ref => <li key={ref.kind + ref.id}>{tr(refLabels[ref.kind])} #{ref.id}
      {onRemove && <Button type="button" size="sm" variant="ghost" aria-label={`${tr('移除')} ${tr(refLabels[ref.kind])} #${ref.id}`} onClick={() => onRemove(ref)}>{tr('移除')}</Button>}
    </li>)}</ul>
  </details>
}

function SavedCard({ card }: { card: SavedHandoff }) {
  return <div className={s.saved}>
    <span className={s.meta}>{card.study_date} · {trf('第 {0} 版', [card.version])}</span>
    <h3>{card.next_lesson}</h3>
    <p>{card.stage}{card.teaching_round != null && ' · ' + trf('第 {0} 轮', [card.teaching_round])}</p>
    <p><b>{tr('下次从这里继续')}</b><br />{card.next_step}</p>
    {card.completed.length > 0 && <div><b>{tr('本次已完成')}</b><ul>{card.completed.map(x => <li key={x}>{x}</li>)}</ul></div>}
    {card.pending_verification.length > 0 && <div><b>{tr('尚未验收')}</b><ul>{card.pending_verification.map(x => <li key={x}>{x}</li>)}</ul></div>}
    <References refs={card.evidence_refs} />
  </div>
}

function Editor({ source, goalId, onSaved, onReload }: { source: HandoffDraft; goalId: number;
  onSaved: (card: SavedHandoff) => void; onReload: () => Promise<void> }) {
  const draft = source.draft
  const [stage, setStage] = useState(draft.stage)
  const [round, setRound] = useState(draft.teaching_round?.toString() ?? '')
  const [lesson, setLesson] = useState(draft.next_lesson)
  const [action, setAction] = useState(draft.next_step)
  const [done, setDone] = useState(draft.completed.join('\n'))
  const [pending, setPending] = useState(draft.pending_verification.join('\n'))
  const [refs, setRefs] = useState(draft.evidence_refs)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  async function submit() {
    if (busy || conflict) return
    const card: HandoffContent = { stage: stage.trim(), teaching_round: round === '' ? null : Number(round),
      next_lesson: lesson.trim(), next_step: action.trim(), completed: lines(done),
      pending_verification: lines(pending), evidence_refs: refs }
    if ([card.pending_verification, card.completed].some(items => items.length > 12 || items.some(x => x.length > 400))) {
      setError(tr('每栏最多 12 行，每行最多 400 字。'))
      return
    }
    setBusy(true)
    setError('')
    try { onSaved((await saveHandoff(goalId, source.study_date, source.expected_version, card)).handoff) }
    catch (cause) {
      if (cause instanceof ApiRequestError && cause.status === 409) {
        setConflict(true)
        setError(tr('另一处已更新这张卡。可先复制当前改动，再读取新版本。'))
      } else setError(getApiErrorMessage(cause, '交接卡保存失败，请重试。'))
    } finally { setBusy(false) }
  }
  return <form className={s.form} onSubmit={e => { e.preventDefault(); void submit() }}>
    <span className={s.meta}>{source.study_date}</span>
    <div className={s.pair}>
      <label>{tr('路线阶段')}<input required maxLength={180} value={stage} onChange={e => setStage(e.target.value)} /></label>
      <label>{tr('教学轮次（可选）')}<input type="number" min={1} max={99} value={round} onChange={e => setRound(e.target.value)} /></label>
    </div>
    <label>{tr('下一课')}<input required value={lesson} maxLength={180} onChange={e => setLesson(e.target.value)} /></label>
    <label>{tr('下次从这里继续')}<textarea required maxLength={400} rows={2} value={action} onChange={e => setAction(e.target.value)} /></label>
    <div className={s.pair}>
      <label>{tr('本次已完成')}<textarea rows={2} value={done} onChange={e => setDone(e.target.value)} /></label>
      <label>{tr('尚未验收')}<textarea rows={2} value={pending} onChange={e => setPending(e.target.value)} /></label>
    </div>
    <References refs={refs} onRemove={ref => setRefs(items => items.filter(item => item.kind !== ref.kind || item.id !== ref.id))} />
    <p className={s.meta}>{tr('请核对草稿后保存。交接内容只记录学习位置，掌握度沿用原有验收记录。')}</p>
    {error && <p role="alert">{error}</p>}
    {conflict && <Button type="button" size="sm" onClick={() => void onReload()}>{tr('读取最新交接卡')}</Button>}
    <div><Button type="submit" variant="primary" loading={busy} disabled={conflict || !stage.trim() || !lesson.trim() || !action.trim()}>
      {tr('保存交接卡')}
    </Button></div>
  </form>
}

function GoalHandoff({ owner, goalId, mode }: { owner?: number; goalId: number; mode: 'read' | 'edit' }) {
  const [receipt, setReceipt] = useState<SavedHandoff | null>(null)
  const read = useQuery({ queryKey: ['latest-handoff', owner, goalId], queryFn: () => latestHandoff(goalId), enabled: mode === 'read', staleTime: 0 })
  const draft = useQuery({ queryKey: ['draft-handoff', owner, goalId], queryFn: () => getHandoffDraft(goalId),
    enabled: mode === 'edit', staleTime: 0, refetchOnWindowFocus: false })
  if (receipt) return <><p role="status">{tr('交接卡已保存')}</p><SavedCard card={receipt} /></>
  const query = mode === 'read' ? read : draft
  if (query.isError) return <div role="alert">{getApiErrorMessage(query.error, '交接卡暂时无法读取。')}
    <Button size="sm" onClick={() => void query.refetch()}>{tr('重试')}</Button></div>
  if (mode === 'read' && read.data) return read.data.handoff ? <SavedCard card={read.data.handoff} /> : <p>{tr('这个目标还没有已保存的交接卡。')}</p>
  if (mode === 'edit' && draft.data) return <Editor key={draft.data.study_date + '/' + draft.data.expected_version} goalId={goalId}
    source={draft.data} onSaved={card => { setReceipt(card); void read.refetch(); void draft.refetch() }}
    onReload={async () => { await draft.refetch() }} />
  return <p role="status">{tr('正在读取交接卡…')}</p>
}

export function LearningHandoff() {
  const owner = useAuthStore(st => st.user?.id)
  const [mode, setMode] = useState<'read' | 'edit' | null>(null)
  const [goalId, setGoalId] = useState<number | null>(null)
  const goals = useQuery({ queryKey: ['handoff-goals', owner], queryFn: () => listGoals('active'), enabled: mode !== null })
  const selected = goalId ?? (goals.data?.length === 1 ? goals.data[0].id : null)
  function open(next: 'read' | 'edit') { setGoalId(null); setMode(next) }
  return <div className={s.entry}>
    <Button size="sm" variant="editorial" onClick={() => open('read')}>{tr('查看上次交接')}</Button>
    <Button size="sm" variant="secondary" icon={<BookOpenCheck />} onClick={() => open('edit')}>{tr('结束今日学习')}</Button>
    <Dialog open={mode !== null} onOpenChange={v => { if (!v) setMode(null) }} width={35}
      title={tr(mode === 'edit' ? '结束今日学习' : '查看上次交接')}
      description={tr(mode === 'edit' ? '确认下次的起点，并记下还需要独立验收的内容。' : '按学习目标查看最近保存的教学位置。')}>
      {mode && <div className={s.body}>
        {goals.isError ? <p role="alert">{tr('目标暂时无法读取。')} <Button size="sm" onClick={() => void goals.refetch()}>{tr('重试')}</Button></p>
          : !goals.data ? <p role="status">{tr('正在读取学习目标…')}</p>
          : goals.data.length === 0 ? <p>{tr('交接卡需要关联一个学习目标。')} <Link to="/goals">{tr('前往学习目标')}</Link></p>
          : <>
            {goals.data.length > 1 && (
              <label className={s.select}>{tr('交接目标')}<select value={selected ?? ''} onChange={e => setGoalId(Number(e.target.value) || null)}>
                <option value="" disabled>{tr('选择要继续的目标')}</option>
                {goals.data.map(goal => <option key={goal.id} value={goal.id}>{goal.title}</option>)}
              </select></label>
            )}
            {selected && <GoalHandoff key={[mode, owner, selected].join('/')} mode={mode} goalId={selected} owner={owner} />}
          </>}
      </div>}
    </Dialog>
  </div>
}
