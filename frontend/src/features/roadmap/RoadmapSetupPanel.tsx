import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { BrainCircuit, CheckCircle2, GitCompareArrows, Route, Sparkles } from 'lucide-react'
import { Button, Checkbox, Dialog, Notice, Textarea } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  completeRoadmapDiagnostic,
  confirmRoadmapDraft,
  createRoadmapDraft,
  nextRoadmapDiagnosticQuestion,
  startRoadmapDiagnostic,
  submitRoadmapDiagnosticAnswer,
  type LearningRoadmap,
  type RoadmapDiagnostic,
  type RoadmapDiagnosticAnswer,
  type RoadmapDiagnosticQuestion,
  type RoadmapDraft,
} from '../../services/learningRoadmapApi'
import { tr } from '../../i18n'
import s from './roadmap.module.css'

function clientId() {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : String(Date.now()) + '-' + Math.random().toString(16).slice(2)
}

function verdictLabel(verdict?: string | null) {
  if (verdict === 'correct') return tr('本题核心理解基本正确')
  if (verdict === 'partial') return tr('本题部分正确，还需要补充')
  if (verdict === 'incorrect') return tr('本题暴露了一个学习缺口')
  return tr('本题暂未完成可靠评价')
}

export function RoadmapSetupPanel({
  roadmap,
  onConfirmed,
}: {
  roadmap: LearningRoadmap
  onConfirmed: () => Promise<unknown> | unknown
}) {
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [run, setRun] = useState<RoadmapDiagnostic | null>(null)
  const [question, setQuestion] = useState<RoadmapDiagnosticQuestion | null>(null)
  const [answer, setAnswer] = useState('')
  const [hintUsed, setHintUsed] = useState(false)
  const [answerResult, setAnswerResult] = useState<RoadmapDiagnosticAnswer | null>(null)
  const [draft, setDraft] = useState<RoadmapDraft | null>(null)
  const [autoShift, setAutoShift] = useState(false)
  const [directionAck, setDirectionAck] = useState(false)
  const [selectedDirection, setSelectedDirection] = useState<'ai_application' | 'english' | 'general'>(roadmap.direction.key)
  const goal = roadmap.goal

  const resetQuestion = () => {
    setAnswer('')
    setHintUsed(false)
    setAnswerResult(null)
  }

  const openSetup = () => {
    if (!goal) {
      navigate('/goals')
      return
    }
    setSelectedDirection(roadmap.direction.key)
    setError(null)
    setOpen(true)
  }

  const begin = async () => {
    if (!goal) return
    setBusy(true)
    setError(null)
    try {
      const started = await startRoadmapDiagnostic(goal.id, selectedDirection)
      setRun(started)
      setQuestion(await nextRoadmapDiagnosticQuestion(started.id))
      resetQuestion()
    } catch (err) {
      setError(getApiErrorMessage(err, tr('无法开始摸底，请稍后重试。')))
    } finally {
      setBusy(false)
    }
  }

  const submit = async () => {
    if (!run || !question?.node_key || !answer.trim()) return
    setBusy(true)
    setError(null)
    try {
      const result = await submitRoadmapDiagnosticAnswer(run.id, {
        node_key: question.node_key,
        answer: answer.trim(),
        hint_used: hintUsed,
        client_answer_id: clientId(),
      })
      setAnswerResult(result)
      setRun(current => current ? { ...current, progress: result.progress } : current)
    } catch (err) {
      setError(getApiErrorMessage(err, tr('提交回答失败，请重试。')))
    } finally {
      setBusy(false)
    }
  }

  const next = async () => {
    if (!run) return
    setBusy(true)
    setError(null)
    try {
      const result = await nextRoadmapDiagnosticQuestion(run.id)
      setQuestion(result)
      resetQuestion()
      if (result.done) {
        setRun(current => current ? {
          ...current,
          status: 'completed',
          progress: result.progress || current.progress,
        } : current)
      }
    } catch (err) {
      setError(getApiErrorMessage(err, tr('读取下一题失败，请重试。')))
    } finally {
      setBusy(false)
    }
  }

  const generate = async () => {
    if (!goal || !run) return
    setBusy(true)
    setError(null)
    try {
      const completed = run.status === 'active'
        ? await completeRoadmapDiagnostic(run.id)
        : run
      setRun(completed)
      if (completed.status === 'completed') {
        setQuestion({ done: true, progress: completed.progress })
        resetQuestion()
      }
      const result = await createRoadmapDraft({
        goal_id: goal.id,
        diagnostic_run_id: completed.id,
        direction_key: selectedDirection,
        use_ai_summary: true,
      })
      setDraft(result)
      setAutoShift(false)
      setDirectionAck(false)
    } catch (err) {
      setError(getApiErrorMessage(err, tr('生成路线草案失败，请重试。')))
    } finally {
      setBusy(false)
    }
  }

  const confirm = async () => {
    if (!draft) return
    setBusy(true)
    setError(null)
    try {
      await confirmRoadmapDraft(draft.id, {
        expected_revision: draft.revision,
        preview_hash: draft.preview_hash,
        auto_shift_unlocked: autoShift,
        direction_change_acknowledged: directionAck,
      })
      await onConfirmed()
      setOpen(false)
      setRun(null)
      setQuestion(null)
      setDraft(null)
      resetQuestion()
    } catch (err) {
      setError(getApiErrorMessage(err, tr('确认路线失败，请刷新草案后重试。')))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <Button size="sm" variant={roadmap.confirmed ? 'secondary' : 'primary'} onClick={openSetup}>
        <BrainCircuit size={15} aria-hidden="true" />
        {goal
          ? roadmap.confirmed ? tr('重新摸底 / 调整路线') : tr('AI 摸底并确认路线')
          : tr('先创建学习目标')}
      </Button>

      <Dialog
        open={open}
        onOpenChange={value => !busy && setOpen(value)}
        title={draft ? tr('确认学习路线草案') : tr('AI 学习摸底')}
        description={draft
          ? tr('草案只有在你确认后才成为正式路线。')
          : tr('用自己的话回答即可；不知道可以直接说不知道。')}
        width={46}
        preventOutsideClose={busy}
      >
        <div className={s.setupFlow}>
          {error && <Notice tone="danger">{error}</Notice>}

          {!draft && !run && goal && (
            <section className={s.setupStart} aria-label={tr('摸底设置')}>
              <div>
                <strong>{tr('这次要摸底的学习方向')}</strong>
                <p>{tr('默认保持当前方向。只有你主动选择其他方向，确认草案时才会修改长期方向。')}</p>
              </div>
              <label className={s.choiceLabel}>
                <span>{tr('学习方向')}</span>
                <select
                  aria-label={tr('这次要摸底的学习方向')}
                  value={selectedDirection}
                  disabled={busy}
                  onChange={event => setSelectedDirection(event.target.value as typeof selectedDirection)}
                >
                  <option value="ai_application">{tr('AI 应用开发 / Agent / RAG')}</option>
                  <option value="english">{tr('英语学习与表达')}</option>
                  <option value="general">{roadmap.direction.key === 'general' ? goal.title : tr('通用自定义学习目标')}</option>
                </select>
              </label>
              {roadmap.confirmed && roadmap.active_version && selectedDirection !== roadmap.active_version.direction_key && (
                <Notice tone="warning">
                  {tr('你选择了不同于当前正式路线的新方向。完成摸底后必须查看差异并再次确认，系统不会自动切换。')}
                </Notice>
              )}
              <div className={s.setupActions}>
                <Button size="sm" variant="primary" disabled={busy} onClick={() => void begin()}>
                  <BrainCircuit size={15} aria-hidden="true" /> {tr('开始摸底')}
                </Button>
              </div>
            </section>
          )}

          {!draft && run && (
            <>
              <div className={s.setupProgress}>
                <span>{tr('摸底进度')}</span>
                <strong>{run.progress.answered}/{run.progress.total}</strong>
                <small>{tr('不要求一次答完；提前生成路线时，没测过的知识点默认标为未测。')}</small>
              </div>

              {question?.done ? (
                <Notice tone="success" title={tr('本轮摸底已完成')}>
                  {tr('可以根据这些回答和已有学习证据生成路线草案。')}
                </Notice>
              ) : question ? (
                <section className={s.diagnosticConversation} aria-label={tr('摸底对话')}>
                  <div className={s.aiBubble}>
                    <span><Sparkles size={14} aria-hidden="true" /> {question.stage_title} · {question.node_title}</span>
                    <p>{question.question}</p>
                  </div>
                  <label className={s.answerField}>
                    <span>{tr('你的回答')}</span>
                    <Textarea
                      autoGrow rows={4} maxHeight={220}
                      value={answer}
                      disabled={Boolean(answerResult) || busy}
                      onChange={event => setAnswer(event.target.value)}
                      placeholder={tr('先按自己的理解回答；不知道也可以直接写“不知道”。')}
                    />
                  </label>
                  {!answerResult && (
                    <Checkbox
                      checked={hintUsed}
                      onCheckedChange={setHintUsed}
                      disabled={busy}
                      label={tr('这次回答看过提示或资料')}
                    />
                  )}
                  {answerResult?.evaluation && (
                    <div className={s.feedbackBubble} data-verdict={answerResult.evaluation.verdict}>
                      <strong>{verdictLabel(answerResult.evaluation.verdict)}</strong>
                      <p>{answerResult.evaluation.feedback}</p>
                      <small>{answerResult.evaluation.graded_by === 'unavailable'
                        ? tr('原回答已保存，但不会提升节点状态。')
                        : tr('这只是摸底证据，不能单次认证“已掌握”。')}</small>
                    </div>
                  )}
                  <div className={s.setupActions}>
                    {!answerResult ? (
                      <Button size="sm" variant="primary" disabled={!answer.trim() || busy} onClick={() => void submit()}>
                        {tr('提交回答')}
                      </Button>
                    ) : (
                      <Button size="sm" variant="secondary" disabled={busy} onClick={() => void next()}>
                        {tr('继续下一题')}
                      </Button>
                    )}
                    {run.progress.answered > 0 && (
                      <Button size="sm" variant="ghost" disabled={busy} onClick={() => void generate()}>
                        {tr('结束摸底并生成草案')}
                      </Button>
                    )}
                  </div>
                </section>
              ) : null}

              {question?.done && (
                <div className={s.setupActions}>
                  <Button size="sm" variant="primary" disabled={busy} onClick={() => void generate()}>
                    <Route size={15} aria-hidden="true" /> {tr('生成路线草案')}
                  </Button>
                </div>
              )}
            </>
          )}

          {draft && (
            <section className={s.draftPreview} aria-label={tr('路线草案预览')}>
              <div className={s.draftSummary}>
                <Sparkles size={18} aria-hidden="true" />
                <div>
                  <strong>{tr('AI 路线说明')}</strong>
                  <p>{draft.ai_summary || tr('已根据摸底和现有证据生成保守候选路线。')}</p>
                </div>
              </div>
              <div className={s.diffCard}>
                <strong><GitCompareArrows size={15} aria-hidden="true" /> {tr('与当前正式路线的差异')}</strong>
                <p>{draft.diff?.direction_changed
                  ? tr('学习方向发生变化') + '：' + (draft.diff.from_direction || tr('无正式路线')) + ' → ' + draft.diff.to_direction
                  : tr('学习方向不变')}</p>
                <p>
                  {tr('新增节点')} {draft.diff?.added_node_keys.length || 0}
                  {' · '}{tr('移除节点')} {draft.diff?.removed_node_keys.length || 0}
                  {draft.diff?.order_changed ? ' · ' + tr('节点顺序有调整') : ''}
                </p>
              </div>
              <div className={s.draftStages}>
                {draft.route.stages.map((stage, index) => (
                  <div key={stage.key} className={s.draftStage}>
                    <span>{String(index + 1).padStart(2, '0')}</span>
                    <div>
                      <strong>{stage.title}</strong>
                      <small>{stage.nodes.length} {tr('个知识节点')} · {stage.exit_criteria}</small>
                      <details>
                        <summary>{tr('查看节点与练习')}</summary>
                        {stage.nodes.map(node => (
                          <p key={node.key}>
                            <b>{node.title}</b> · {node.required ? tr('必修') : tr('选修')}
                            <br />{node.assessment_criteria}
                          </p>
                        ))}
                      </details>
                    </div>
                  </div>
                ))}
              </div>
              {draft.diff?.direction_changed && (
                <Checkbox
                  checked={directionAck}
                  onCheckedChange={setDirectionAck}
                  label={tr('我确认要修改长期学习方向；旧路线仍会保留在历史版本中。')}
                />
              )}
              <Checkbox
                checked={autoShift}
                onCheckedChange={setAutoShift}
                label={tr('以后允许系统自动移动未锁定的每日任务（阶段 B 生效，不会修改学习方向）')}
              />
              <Notice tone="ink">
                {tr('确认后只冻结方向和核心阶段/节点；后续真实学习证据仍会更新节点状态。')}
              </Notice>
              <div className={s.setupActions}>
                <Button
                  size="sm" variant="primary"
                  disabled={busy || Boolean(draft.diff?.direction_changed && !directionAck)}
                  onClick={() => void confirm()}
                >
                  <CheckCircle2 size={15} aria-hidden="true" /> {tr('确认并保存正式路线')}
                </Button>
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => setDraft(null)}>
                  {tr('返回摸底')}
                </Button>
                <Button size="sm" variant="secondary" disabled={busy} onClick={() => {
                  setOpen(false)
                  navigate(`/roadmap?goal_id=${draft.goal_id}&draft=${draft.id}`)
                }}>
                  {tr('在画布中编辑')}
                </Button>
              </div>
            </section>
          )}
        </div>
      </Dialog>
    </>
  )
}
