import { useEffect, useState } from 'react'
import { Button } from '../../ui'
import {
  confirmInterviewRemediation, getTaskInterviewAttempts, type InterviewAttemptRecord,
} from '../../services/learningApi'

const futureDay = () => new Date(Date.now() + 48 * 60 * 60 * 1000).toISOString().slice(0, 10)

export function InterviewRemediationPanel({
  evaluationId, taskId, suggestions,
}: {
  evaluationId: number
  taskId: number
  suggestions: string[]
}) {
  const [attempts, setAttempts] = useState<InterviewAttemptRecord[]>([])
  const [selected, setSelected] = useState<string[]>([])
  const [dueDate, setDueDate] = useState(futureDay)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState<{ actions: string[]; due_date: string } | null>(null)

  useEffect(() => {
    let active = true
    setSaved(null)
    setSelected([])
    setError('')
    getTaskInterviewAttempts(taskId).then(rows => {
      if (!active) return
      setAttempts(rows)
      const current = rows.find(row => row.id === evaluationId)
      if (current?.remediation) setSaved(current.remediation)
    }).catch(() => {
      if (active) setError('历史检测记录暂时无法读取，可稍后重试。')
    })
    return () => { active = false }
  }, [evaluationId, taskId])

  const toggle = (action: string) => {
    setSelected(old => old.includes(action) ? old.filter(item => item !== action) :
      old.length >= 2 ? old : [...old, action])
  }

  const confirm = async () => {
    if (!selected.length) { setError('请先勾选 1～2 项补学行动。'); return }
    setSaving(true)
    setError('')
    try {
      const result = await confirmInterviewRemediation(evaluationId, selected, dueDate)
      setSaved(result.remediation)
    } catch {
      setError('保存补学决定失败。没有修改学习任务，请核对日期或稍后重试。')
    } finally {
      setSaving(false)
    }
  }

  const older = attempts.filter(item => item.id !== evaluationId)
  return (
    <section aria-label="面试检测追踪与补学" style={{ display: 'grid', gap: '0.65rem' }}>
      <strong>面试检测 · 补学与复测</strong>
      <p>仅记录这次口头评估，不会自动完成任务、提升工程掌握等级或修改学习排期。</p>
      <p>本任务有 {older.length} 次历史面试检测；以后再次答题会保留新的记录，便于比较。</p>
      {saved ? (
        <div role="status">
          <strong>已确认补学计划（不自动创建任务）</strong>
          <ul>{saved.actions.map(item => <li key={item}>{item}</li>)}</ul>
          <p>建议复测日期：{saved.due_date}。届时请在同一知识点选择不同场景无提示回答。</p>
        </div>
      ) : (
        <>
          {suggestions.length > 0 ? (
            <fieldset style={{ border: 0, padding: 0 }}>
              <legend>选择最多两项需要补学的内容（需手动确认）</legend>
              {suggestions.map((action, i) => (
                <label key={i} style={{ display: 'flex', alignItems: 'flex-start', gap: 8, marginBlock: 7 }}>
                  <input type="checkbox" checked={selected.includes(action)} onChange={() => toggle(action)} />
                  <span>{action}</span>
                </label>
              ))}
            </fieldset>
          ) : <p>本次评估没有生成补学建议，可先查看错误原因后重新检测。</p>}
          <label style={{ display: 'grid', gap: 5 }}>
            计划复测日期（仅作为记录，不会自动发送提醒）
            <input type="date" value={dueDate} min={futureDay()} onChange={e => setDueDate(e.target.value)} />
          </label>
          <Button variant="secondary" disabled={saving || !selected.length} onClick={() => void confirm()}>
            {saving ? '正在保存…' : '确认补学计划'}
          </Button>
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  )
}
