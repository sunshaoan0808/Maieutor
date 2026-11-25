import { useEffect, useState } from 'react'
import { Button, Notice, Textarea, toast } from '../../ui'
import {
  startConnectionPractice,
  submitConnectionPractice,
  undoConnectionPractice,
  type ConnectionCard,
  type ConnectionMode,
  type ConnectionResult,
} from '../../services/conceptConnectionPracticeApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { tr } from '../../i18n'
import s from './agent.module.css'

const MODES: Array<{ id: ConnectionMode; label: string }> = [
  { id: 'explain', label: '先看关联' },
  { id: 'self_connect', label: '自己解释关系' },
  { id: 'cloze', label: '填空回忆' },
]

const VERDICT: Record<string, string> = {
  correct: '本次回答符合关系依据',
  partial: '部分正确，还缺一个关键条件',
  incorrect: '这次理解有偏差',
  unverified: '未自动判分，请对照参考关系自查',
}

/**
 * P0 is intentionally opt-in in the Agent knowledge association panel.
 * Only confirmed + evidenced prerequisite links produce practice cards;
 * attempts do not write mastery or create/confirm graph edges.
 */
export function ConceptConnectionPractice({ text, onNavigate }: { text: string; onNavigate?: (path: string) => void }) {
  const [mode, setMode] = useState<ConnectionMode>('explain')
  const [card, setCard] = useState<ConnectionCard | null>(null)
  const [answer, setAnswer] = useState('')
  const [attemptId, setAttemptId] = useState<string | null>(null)
  const [result, setResult] = useState<ConnectionResult | null>(null)
  const [busy, setBusy] = useState<'start' | 'submit' | 'undo' | null>(null)
  const [confusedCount, setConfusedCount] = useState(0)
  const [showReference, setShowReference] = useState(false)

  useEffect(() => {
    setCard(null)
    setResult(null)
    setAttemptId(null)
    setAnswer('')
    setConfusedCount(0)
    setShowReference(false)
  }, [text])

  const changeMode = (next: ConnectionMode) => {
    setMode(next)
    setCard(null)
    setResult(null)
    setAttemptId(null)
    setAnswer('')
    setShowReference(false)
    setConfusedCount(0)
  }

  const start = async () => {
    setBusy('start')
    try {
      const next = await startConnectionPractice(text.trim(), mode)
      setCard(next)
      setResult(null)
      setAttemptId(null)
      setAnswer('')
      setShowReference(false)
      setConfusedCount(0)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '连接练习生成失败'))
    } finally { setBusy(null) }
  }

  const submit = async (use_ai: boolean) => {
    if (!card?.available || card.mode === 'explain' || !answer.trim()) {
      toast.warning(tr('先用自己的话回答，再选择检查方式'))
      return
    }
    const id = attemptId ?? crypto.randomUUID()
    setAttemptId(id)
    setBusy('submit')
    try {
      const response = await submitConnectionPractice({
        edge_id: card.edge_id, mode: card.mode, answer: answer.trim(),
        attempt_id: id, use_ai,
      })
      setResult(response)
      if (response.verdict === 'incorrect' || response.verdict === 'partial') {
        setConfusedCount(previous => {
          const next = previous + 1
          if (next >= 2) setShowReference(true)
          return next
        })
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error, '答案检查失败，请重试'))
    } finally { setBusy(null) }
  }

  const retry = () => {
    setAnswer('')
    setAttemptId(null)
    setResult(null)
  }

  const undo = async () => {
    if (!attemptId) return
    setBusy('undo')
    try {
      await undoConnectionPractice(attemptId)
      retry()
      toast.success(tr('这次练习记录已撤销'))
    } catch (error) {
      toast.error(getApiErrorMessage(error, '撤销失败'))
    } finally { setBusy(null) }
  }

  const active = card?.available ? card : null

  return (
    <section className={s.connectionPractice} aria-label={tr('知识关联练习')}>
      <div className={s.rowHead}>
        <h3 className={s.rowTitle}>{tr('练一次知识连接')}</h3>
        <span className={s.meta}>{tr('一次只练一条 · 不改变掌握度')}</span>
      </div>
      <p className={s.meta}>{tr('只使用你已确认、并有笔记、错题或来源证据的先修关系。广度摸底时可以跳过。')}</p>
      <div className={s.connectionModes} role="group" aria-label={tr('关联练习方式')}>
        {MODES.map(item => (
          <Button key={item.id} size="sm" variant={mode === item.id ? 'secondary' : 'ghost'}
            aria-pressed={mode === item.id}
            disabled={busy !== null} onClick={() => changeMode(item.id)}>
            {tr(item.label)}
          </Button>
        ))}
      </div>
      <Button size="sm" variant="secondary" loading={busy === 'start'} disabled={!text.trim() || busy !== null}
        onClick={() => void start()}>{tr('基于当前内容生成一条')}</Button>

      {card && !card.available && (
        <div className={s.connectionFeedback}>
          <Notice tone="ink">{tr(card.reason)}</Notice>
          <p className={s.meta}>{tr('先到知识图谱确认先修关系，再写一条包含先修概念名称的学习笔记，系统才能依据真实来源出题。')}</p>
          {onNavigate && (
            <div className={s.connectionModes}>
              <Button size="sm" variant="secondary" onClick={() => onNavigate('/graph')}>{tr('查看知识图谱')}</Button>
              <Button size="sm" variant="ghost" onClick={() => onNavigate('/notes')}>{tr('打开学习笔记')}</Button>
            </div>
          )}
        </div>
      )}
      {active && (
        <div className={s.connectionCard}>
          <p className={s.connectionPrompt}>{active.prompt}</p>
          <p className={s.meta}>{tr('关系：')}{active.prerequisite.name} → {active.target.name}{tr('（已确认先修关系）')}</p>
          <div className={s.connectionEvidence}>
            <strong>{tr('来源依据')}</strong>
            {active.evidence.map(source => (
              <span key={`${source.kind}:${source.id}`} className={s.meta}>
                {tr(source.kind === 'note' ? '笔记' : source.kind === 'wrong_question' ? '错题' : '已审核关系证据')}：
                {source.route && source.route.startsWith('/') && !source.route.startsWith('//') && onNavigate ? (
                  <button type="button" className={s.linkLike} onClick={() => onNavigate(source.route!)}>
                    {source.title || `#${source.id}`}
                  </button>
                ) : (source.title || `#${source.id}`)}
              </span>
            ))}
          </div>
          {active.mode === 'explain' ? (
            <p className={s.meta}>{tr('此处只解释已验证的先修方向；具体技术原理仍需回看来源，避免凭空推断。')}</p>
          ) : (
            <>
              <Textarea rows={2} autoGrow maxLength={500} value={answer} disabled={busy !== null || Boolean(result)}
                aria-label={tr('你的关联解释')} placeholder={tr(active.mode === 'cloze' ? '填写先修概念名称或同义别名' : '用一句话解释两个概念的关系')}
                onChange={event => setAnswer(event.target.value)} />
              {!result ? (
                <div className={s.connectionModes}>
                  <Button size="sm" variant="primary" disabled={!answer.trim() || busy !== null}
                    loading={busy === 'submit'} onClick={() => void submit(true)}>
                    {tr('请 AI 判断（可能消耗模型额度）')}
                  </Button>
                  <Button size="sm" variant="secondary" disabled={!answer.trim() || busy !== null}
                    onClick={() => void submit(false)}>{tr('只对照参考答案')}</Button>
                </div>
              ) : (
                <div className={s.connectionFeedback} role="status">
                  <strong>{tr(VERDICT[result.verdict] ?? VERDICT.unverified)}</strong>
                  <p>{result.feedback}</p>
                  {result.ai_used && <span className={s.meta}>{tr('AI 评估，仅供参考')}</span>}
                  <div className={s.connectionModes}>
                    <Button size="sm" variant="secondary" disabled={busy !== null} onClick={retry}>{tr('再试一次')}</Button>
                    <Button size="sm" variant="ghost" loading={busy === 'undo'} disabled={busy !== null}
                      onClick={() => void undo()}>{tr('撤销本次记录')}</Button>
                  </div>
                </div>
              )}
              {(!showReference && !result) && (
                <Button size="sm" variant="ghost" onClick={() => setShowReference(true)}>{tr('我没理解，直接看解释')}</Button>
              )}
              {(showReference || Boolean(result)) && (
                <div className={s.connectionFeedback}>
                  {confusedCount >= 2 && <p className={s.meta}>{tr('已连续两次遇到困难，先看核心关系，不再继续追问。')}</p>}
                  <strong>{tr('参考关系')}</strong>
                  <p>{active.reference}</p>
                  <p className={s.meta}>{tr('这不是对概念掌握度、关系掌握度或迁移能力的认证。')}</p>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </section>
  )
}
