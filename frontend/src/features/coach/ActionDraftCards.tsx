import { useState } from 'react'
import { apiFetch } from '../../services/apiClient'
import type { ChatActionDraft } from '../../services/chatApi'
import type { AgentWriteDraftResponse, AgentWriteIntent } from '../../services/agentApi'
import { WriteDraftDialog } from './WriteDraftDialog'
import { PlanProposalCard } from '../learning/PlanProposalCard'
import { toast } from '../../ui'
import { useLocaleStore } from '../../i18n'

const titleZh: Record<ChatActionDraft['intent'], string> = {
  create_note: '准备创建笔记',
  create_goal_tasks: '准备创建学习任务',
  propose_study_plan: '准备学习方案',
  add_daily_plan_items: '准备添加今日计划',
  create_review_cards: '准备创建复习卡',
  add_wrong_question: '准备加入错题本',
}

const titleEn: Record<ChatActionDraft['intent'], string> = {
  create_note: 'Create a note',
  create_goal_tasks: 'Create learning tasks',
  propose_study_plan: 'Study plan alternatives',
  add_daily_plan_items: 'Add items to the daily plan',
  create_review_cards: 'Create review cards',
  add_wrong_question: 'Add a mistake to the notebook',
}

const existingEditor = new Set(['create_note', 'create_goal_tasks', 'add_daily_plan_items'])

async function decide(draft: ChatActionDraft, action: 'confirm' | 'dismiss', payload?: Record<string, unknown>) {
  return apiFetch<ChatActionDraft>(`/api/chat/action-drafts/${draft.id}/${action}`, {
    method: 'POST',
    ...(action === 'confirm' ? { body: JSON.stringify({ payload }) } : {}),
  })
}

export function ActionDraftCards({ drafts }: { drafts: ChatActionDraft[] }) {
  const en = useLocaleStore(s => s.locale) === 'en-US'
  const title = en ? titleEn : titleZh
  const [changed, setChanged] = useState<Record<number, ChatActionDraft>>({})
  const [busy, setBusy] = useState(false)
  const [editing, setEditing] = useState<ChatActionDraft | null>(null)
  const [editorPayload, setEditorPayload] = useState<Record<string, unknown>>({})
  const [raw, setRaw] = useState('')
  const resolved = drafts.map(d => changed[d.id] || d)
  if (!resolved.length) return null

  const act = async (draft: ChatActionDraft, action: 'confirm' | 'dismiss',
                     payload?: Record<string, unknown>) => {
    const updated = await decide(draft, action, payload)
    setChanged(previous => ({ ...previous, [draft.id]: updated }))
    return updated
  }
  const perform = async (draft: ChatActionDraft, action: 'confirm' | 'dismiss',
                         payload?: Record<string, unknown>) => {
    setBusy(true)
    try {
      await act(draft, action, payload)
      if (action === 'confirm') toast.success(en ? 'Saved after confirmation' : '已按确认内容写入')
      setEditing(null)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : (en ? 'Could not update draft' : '草案操作失败'))
    } finally {
      setBusy(false)
    }
  }
  const openEdit = (draft: ChatActionDraft) => {
    setEditing(draft)
    setEditorPayload(draft.payload)
    setRaw(JSON.stringify(draft.payload, null, 2))
  }
  // Plans require a dated full-preview confirmation. They must NEVER
  // be included in the generic multi-draft one-click approval.
  const pending = resolved.filter(d => d.status === 'pending'
    && d.intent !== 'propose_study_plan')

  return (
    <div style={{ display: 'grid', gap: 9, margin: '12px 0' }} aria-label={en ? 'Write drafts' : '写入草案'}>
      {resolved.length > 1 && pending.length > 1 && (
        <div><button type="button" disabled={busy} onClick={() => {
          setBusy(true)
          void (async () => {
            try {
              for (const item of pending) await act(item, 'confirm')
              toast.success(en ? 'All pending drafts confirmed' : '已确认所有待写入草案')
            } catch { toast.error(en ? 'Some drafts failed; review each one' : '部分草案写入失败，请逐条核对') }
            finally { setBusy(false) }
          })()
        }}>{en ? `Confirm all (${pending.length})` : `全部确认（${pending.length} 项）`}</button></div>
      )}
      {resolved.map(draft => draft.intent === 'propose_study_plan' ? (
        <PlanProposalCard key={draft.id} draft={draft} />
      ) : (
        <div key={draft.id} style={{ padding: 12, borderRadius: 10, border: '1px solid var(--mx-border, #ccc)' }}>
          <strong style={{ fontSize: 13 }}>{title[draft.intent] || draft.intent}</strong>
          {draft.tool_call_id.startsWith('auto_wrong:') && (
            <span style={{ marginLeft: 8, fontSize: 11, color: 'var(--mx-text-3)' }}>
              {en ? 'Found after the chat' : '对话后自动发现'}
            </span>
          )}
          <p style={{ fontSize: 12, whiteSpace: 'pre-wrap', margin: '8px 0' }}>
            {JSON.stringify(draft.payload, null, 2).slice(0, 1000)}
          </p>
          {draft.status === 'pending' ? (
            <div style={{ display: 'flex', gap: 12, fontSize: 13 }}>
              <button type="button" disabled={busy} onClick={() => void perform(draft, 'confirm')}>{en ? 'Confirm & save' : '确认写入'}</button>
              <button type="button" disabled={busy} onClick={() => openEdit(draft)}>{en ? 'Edit' : '编辑'}</button>
              <button type="button" disabled={busy} onClick={() => void perform(draft, 'dismiss')}>{en ? 'Dismiss' : '不要'}</button>
            </div>
          ) : <span style={{ fontSize: 12 }}>
            {draft.status === 'confirmed' ? (en ? 'Saved' : '已写入') : draft.status === 'dismissed' ? (en ? 'Dismissed' : '已放弃') : (en ? 'Expired' : '已过期')}
          </span>}
        </div>
      ))}
      {editing && existingEditor.has(editing.intent) && (
        <WriteDraftDialog
          draft={{
            intent: editing.intent as AgentWriteIntent,
            draft: editorPayload,
            summary: title[editing.intent],
            requires_confirmation: true,
          } as AgentWriteDraftResponse}
          busy={busy}
          onChange={next => setEditorPayload(next.draft)}
          onCancel={() => setEditing(null)}
          onConfirm={() => void perform(editing, 'confirm', editorPayload)}
        />
      )}
      {editing && !existingEditor.has(editing.intent) && (
        <div role="dialog" aria-modal="true" aria-label={en ? 'Edit write draft' : '修改写入草案'}
          style={{ border: '1px solid var(--mx-border, #bbb)', padding: 12, borderRadius: 10 }}>
          <p>{en ? 'Review and edit these fields. Nothing is saved until you confirm.' : '请核对并编辑草案字段，只有确认后才会写入。'}</p>
          <textarea style={{ width: '100%', minHeight: 180 }} value={raw}
            onChange={e => setRaw(e.target.value)} aria-label={en ? 'Draft JSON content' : '草案 JSON 内容'} />
          <div style={{ display: 'flex', gap: 12, marginTop: 8 }}>
            <button type="button" disabled={busy} onClick={() => {
              try {
                const parsed = JSON.parse(raw)
                if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error()
                void perform(editing, 'confirm', parsed)
              } catch { toast.error(en ? 'Draft must be a JSON object' : '草案格式必须是 JSON 对象') }
            }}>{en ? 'Save edited draft' : '确认写入修改稿'}</button>
            <button type="button" disabled={busy} onClick={() => setEditing(null)}>{en ? 'Cancel' : '取消'}</button>
          </div>
        </div>
      )}
    </div>
  )
}
