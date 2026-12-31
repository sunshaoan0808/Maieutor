import { useContext, useRef, useState } from 'react'
import { QueryClientContext, type QueryClient } from '@tanstack/react-query'
import {
  Check,
  FileText,
  Layers,
  ListChecks,
  Pencil,
  Plus,
  ShieldCheck,
  Target,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import { apiFetch } from '../../services/apiClient'
import type { ChatActionDraft } from '../../services/chatApi'
import type { AgentWriteDraftResponse, AgentWriteIntent } from '../../services/agentApi'
import { qk, queryClient } from '../../app/queryClient'
import { syncEngine } from '../../sync/SyncEngine'
import { WriteDraftDialog } from './WriteDraftDialog'
import { PlanProposalCard } from '../learning/PlanProposalCard'
import { Badge, Button, Dialog, Field, GlassCapsule, IconButton, Input, SplitAction, Textarea, toast } from '../../ui'
import { useLocaleStore } from '../../i18n'
import s from './actionDraftCards.module.css'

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

const NOTE_TYPE_ZH: Record<string, string> = {
  general: '普通',
  idea: '灵感',
  method: '方法',
  summary: '总结',
  question: '问题',
  resource: '资料',
}

const NOTE_TYPE_EN: Record<string, string> = {
  general: 'General',
  idea: 'Idea',
  method: 'Method',
  summary: 'Summary',
  question: 'Question',
  resource: 'Resource',
}

const TASK_TYPE_ZH: Record<string, string> = {
  learn: '学习',
  review: '复习',
  practice: '练习',
  summarize: '总结',
}

const TASK_TYPE_EN: Record<string, string> = {
  learn: 'Learn',
  review: 'Review',
  practice: 'Practice',
  summarize: 'Summarize',
}

const EXISTING_EDITOR = new Set<ChatActionDraft['intent']>([
  'create_note',
  'create_goal_tasks',
  'add_daily_plan_items',
])

type DraftTaskItem = {
  title?: string
  description?: string
  task_type?: string
  planned_date?: string | null
}

type DraftReviewCardItem = {
  front: string
  back: string
  tags: string
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function asStringList(value: unknown): string[] {
  if (Array.isArray(value)) return value.map(item => String(item ?? '').trim()).filter(Boolean)
  if (typeof value === 'string') return value.split(/[,，\s]+/).map(item => item.trim()).filter(Boolean)
  return []
}

function asTaskItems(value: unknown): DraftTaskItem[] {
  if (!Array.isArray(value)) return []
  return value.filter((item): item is DraftTaskItem => Boolean(item && typeof item === 'object'))
}

function asReviewCards(value: unknown): DraftReviewCardItem[] {
  if (!Array.isArray(value)) return []
  return value
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
    .map(item => ({
      front: typeof item.front === 'string' ? item.front : '',
      back: typeof item.back === 'string' ? item.back : '',
      tags: typeof item.tags === 'string' ? item.tags : asStringList(item.tags).join(', '),
    }))
}

function draftIcon(intent: ChatActionDraft['intent']) {
  switch (intent) {
    case 'create_note':
      return <FileText aria-hidden />
    case 'create_goal_tasks':
      return <Target aria-hidden />
    case 'add_daily_plan_items':
      return <ListChecks aria-hidden />
    case 'create_review_cards':
      return <Layers aria-hidden />
    case 'add_wrong_question':
      return <TriangleAlert aria-hidden />
    default:
      return <FileText aria-hidden />
  }
}

function invalidateForIntent(qc: QueryClient, intent: ChatActionDraft['intent']) {
  void qc.invalidateQueries({ queryKey: qk.dashboard })
  void qc.invalidateQueries({ queryKey: qk.dayProgress })
  switch (intent) {
    case 'create_note':
      void qc.invalidateQueries({ queryKey: ['notes'] })
      break
    case 'create_goal_tasks':
      void qc.invalidateQueries({ queryKey: qk.goals })
      void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
      void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
      break
    case 'add_daily_plan_items':
      void qc.invalidateQueries({ queryKey: qk.goals })
      void qc.invalidateQueries({ queryKey: ['plans'] })
      void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
      void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
      break
    case 'create_review_cards':
      void qc.invalidateQueries({ queryKey: ['anki'] })
      void qc.invalidateQueries({ queryKey: qk.reviewDue })
      void qc.invalidateQueries({ queryKey: ['review'] })
      break
    case 'add_wrong_question':
      void qc.invalidateQueries({ queryKey: qk.wrongQuestions })
      void qc.invalidateQueries({ queryKey: qk.reviewDue })
      void qc.invalidateQueries({ queryKey: ['review'] })
      break
    default:
      break
  }
}

async function decide(draft: ChatActionDraft, action: 'confirm' | 'dismiss', payload?: Record<string, unknown>) {
  return apiFetch<ChatActionDraft>(`/api/chat/action-drafts/${draft.id}/${action}`, {
    method: 'POST',
    ...(action === 'confirm' ? { body: JSON.stringify({ payload }) } : {}),
  })
}

function DraftPreview({ draft, en }: { draft: ChatActionDraft; en: boolean }) {
  const payload = (draft.payload ?? {}) as Record<string, unknown>
  const taskTypeLabel = en ? TASK_TYPE_EN : TASK_TYPE_ZH
  const noteTypeLabel = en ? NOTE_TYPE_EN : NOTE_TYPE_ZH

  if (draft.intent === 'create_note') {
    const noteTitle = asString(payload.title) || (en ? 'Untitled note' : '对话笔记')
    const content = asString(payload.content)
    const noteType = asString(payload.note_type)
    const tags = asStringList(payload.tags).slice(0, 6)
    return (
      <div className={s.preview}>
        <div className={s.previewTitleRow}>
          <p className={s.previewHeading}>{noteTitle}</p>
          {noteType && noteType !== 'general' && (
            <Badge tone="ink">{noteTypeLabel[noteType] || noteType}</Badge>
          )}
        </div>
        {content && <p className={s.previewBody}>{content}</p>}
        {tags.length > 0 && (
          <div className={s.chips}>
            {tags.map(tag => (
              <span key={tag} className={s.chip}>#{tag}</span>
            ))}
          </div>
        )}
      </div>
    )
  }

  if (draft.intent === 'create_goal_tasks') {
    const goalTitle = asString(payload.goal_title)
    const goalDesc = asString(payload.goal_description)
    const existingGoalId = payload.existing_goal_id
    const tasks = asTaskItems(payload.tasks)
    const visible = tasks.slice(0, 6)
    return (
      <div className={s.preview}>
        {goalTitle && (
          <div className={s.previewTitleRow}>
            <p className={s.previewHeading}>{goalTitle}</p>
            {Boolean(existingGoalId) && (
              <Badge tone="ink">{en ? 'Existing goal' : '复用已有目标'}</Badge>
            )}
          </div>
        )}
        {goalDesc && <p className={s.previewMeta}>{goalDesc}</p>}
        {visible.length > 0 && (
          <ul className={s.itemList}>
            {visible.map((item, idx) => (
              <li key={idx} className={s.itemRow}>
                <span className={s.itemTitle}>{asString(item.title) || (en ? `Task ${idx + 1}` : `任务 ${idx + 1}`)}</span>
                <span className={s.itemMeta}>
                  {item.task_type && (
                    <span className={s.itemKind}>{taskTypeLabel[item.task_type] || item.task_type}</span>
                  )}
                  {item.planned_date && <span>{item.planned_date}</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
        {tasks.length > visible.length && (
          <p className={s.moreCount}>
            {en ? `+${tasks.length - visible.length} more tasks` : `另有 ${tasks.length - visible.length} 项任务`}
          </p>
        )}
      </div>
    )
  }

  if (draft.intent === 'add_daily_plan_items') {
    const date = asString(payload.date)
    const items = asTaskItems(payload.items)
    const visible = items.slice(0, 6)
    return (
      <div className={s.preview}>
        {date && (
          <p className={s.previewMeta}>
            {en ? `Plan date: ${date}` : `计划日期：${date}`}
          </p>
        )}
        {visible.length > 0 && (
          <ul className={s.itemList}>
            {visible.map((item, idx) => (
              <li key={idx} className={s.itemRow}>
                <span className={s.itemTitle}>{asString(item.title) || (en ? `Item ${idx + 1}` : `计划项 ${idx + 1}`)}</span>
                <span className={s.itemMeta}>
                  {item.task_type && (
                    <span className={s.itemKind}>{taskTypeLabel[item.task_type] || item.task_type}</span>
                  )}
                  {item.planned_date && item.planned_date !== date && <span>{item.planned_date}</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
        {items.length > visible.length && (
          <p className={s.moreCount}>
            {en ? `+${items.length - visible.length} more items` : `另有 ${items.length - visible.length} 项计划`}
          </p>
        )}
      </div>
    )
  }

  if (draft.intent === 'create_review_cards') {
    const cards = asReviewCards(payload.cards)
    const visible = cards.slice(0, 4)
    return (
      <div className={s.preview}>
        <p className={s.previewMeta}>
          {en ? `${cards.length} review card${cards.length === 1 ? '' : 's'}` : `共 ${cards.length} 张复习卡`}
        </p>
        {visible.length > 0 && (
          <ul className={s.cardList}>
            {visible.map((card, idx) => {
              const tags = asStringList(card.tags)
              return (
                <li key={idx} className={s.qaItem}>
                  <div className={s.qaRow}>
                    <span className={s.qaLabel}>{en ? 'Front' : '正面'}</span>
                    <span className={s.qaValue}>{card.front || '—'}</span>
                  </div>
                  <div className={s.qaRow}>
                    <span className={s.qaLabel}>{en ? 'Back' : '背面'}</span>
                    <span className={s.qaBack}>{card.back || '—'}</span>
                  </div>
                  {tags.length > 0 && (
                    <div className={s.chips}>
                      {tags.map(tag => <span key={tag} className={s.chip}>#{tag}</span>)}
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        )}
        {cards.length > visible.length && (
          <p className={s.moreCount}>
            {en ? `+${cards.length - visible.length} more cards` : `另有 ${cards.length - visible.length} 张复习卡`}
          </p>
        )}
      </div>
    )
  }

  if (draft.intent === 'add_wrong_question') {
    const content = asString(payload.content)
    const answer = asString(payload.answer)
    const explanation = asString(payload.explanation)
    const knowledgePoint = asString(payload.knowledge_point)
    return (
      <div className={s.preview}>
        {knowledgePoint && (
          <div className={s.previewTitleRow}>
            <Badge tone="evidence">{knowledgePoint}</Badge>
          </div>
        )}
        <div className={s.wqBlock}>
          {content && (
            <div className={s.wqSection}>
              <span className={s.wqLabel}>{en ? 'Question' : '题目'}</span>
              <p className={s.wqText}>{content}</p>
            </div>
          )}
          {answer && (
            <div className={s.wqSection}>
              <span className={s.wqLabel}>{en ? 'Answer' : '参考答案'}</span>
              <p className={s.wqMuted}>{answer}</p>
            </div>
          )}
          {explanation && (
            <div className={s.wqSection}>
              <span className={s.wqLabel}>{en ? 'Explanation' : '解析与错因'}</span>
              <p className={s.wqMuted}>{explanation}</p>
            </div>
          )}
        </div>
      </div>
    )
  }

  return (
    <div className={s.preview}>
      <p className={s.previewMeta}>
        {en ? 'Review this draft before saving.' : '请核对草案内容后再确认写入。'}
      </p>
    </div>
  )
}

function ReviewCardsDraftDialog({
  payload,
  busy,
  en,
  onChange,
  onConfirm,
  onCancel,
}: {
  payload: Record<string, unknown>
  busy: boolean
  en: boolean
  onChange: (next: Record<string, unknown>) => void
  onConfirm: (cleaned: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const cards = asReviewCards(payload.cards)
  const list = cards.length > 0 ? cards : [{ front: '', back: '', tags: '' }]
  const updateCard = (index: number, patch: Partial<DraftReviewCardItem>) => {
    const next = list.map((card, i) => (i === index ? { ...card, ...patch } : card))
    onChange({ ...payload, cards: next })
  }
  const removeCard = (index: number) => {
    onChange({ ...payload, cards: list.filter((_, i) => i !== index) })
  }
  const addCard = () => {
    if (list.length >= 12) return
    onChange({ ...payload, cards: [...list, { front: '', back: '', tags: '' }] })
  }

  const validCards = list
    .map(card => ({ front: card.front.trim(), back: card.back.trim(), tags: card.tags.trim() }))
    .filter(card => card.front && card.back)
  const invalid = validCards.length === 0 || list.some(card => !card.front.trim() || !card.back.trim())

  return (
    <Dialog
      open
      onOpenChange={open => !open && !busy && onCancel()}
      width={42}
      title={en ? 'Edit review cards' : '编辑复习卡草案'}
      description={en ? 'Review each card front and back. Nothing is saved until you confirm.' : '请核对每张复习卡的正反面内容，只有确认后才会写入。'}
      footerStart={
        <span className={s.writeGuard}>
          <ShieldCheck aria-hidden />
          {en ? 'Saved only after your confirmation.' : '只有用户确认后才允许写入。'}
        </span>
      }
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            {en ? 'Cancel' : '取消'}
          </Button>
          <Button
            variant="primary"
            loading={busy}
            disabled={invalid}
            onClick={() => onConfirm({ ...payload, cards: validCards })}
          >
            {en ? 'Save edited draft' : '确认写入修改稿'}
          </Button>
        </>
      }
    >
      <div className={s.dialogFields}>
        <div className={s.editorCardList}>
          {list.map((card, idx) => (
            <div key={idx} className={s.editorCardItem}>
              <div className={s.editorCardHead}>
                <span className={s.editorCardIndex}>
                  {en ? `Card ${idx + 1}` : `卡片 ${idx + 1}`}
                </span>
                {list.length > 1 && (
                  <IconButton
                    label={en ? `Remove card ${idx + 1}` : `删除第 ${idx + 1} 张卡片`}
                    size="sm"
                    noTooltip
                    disabled={busy}
                    onClick={() => removeCard(idx)}
                  >
                    <Trash2 />
                  </IconButton>
                )}
              </div>
              <Field
                label={en ? 'Front (question / prompt)' : '正面（问题 / 提示）'}
                htmlFor={`rc-front-${idx}`}
                error={!card.front.trim() ? (en ? 'Front cannot be empty' : '正面内容不能为空') : undefined}
              >
                <Textarea
                  id={`rc-front-${idx}`}
                  autoGrow
                  maxHeight={160}
                  value={card.front}
                  onChange={e => updateCard(idx, { front: e.target.value })}
                />
              </Field>
              <Field
                label={en ? 'Back (answer / key point)' : '背面（答案 / 要点）'}
                htmlFor={`rc-back-${idx}`}
                error={!card.back.trim() ? (en ? 'Back cannot be empty' : '背面内容不能为空') : undefined}
              >
                <Textarea
                  id={`rc-back-${idx}`}
                  autoGrow
                  maxHeight={180}
                  value={card.back}
                  onChange={e => updateCard(idx, { back: e.target.value })}
                />
              </Field>
              <Field label={en ? 'Tags' : '标签'} optional htmlFor={`rc-tags-${idx}`}>
                <Input
                  id={`rc-tags-${idx}`}
                  size="sm"
                  value={card.tags}
                  placeholder={en ? 'Comma-separated tags' : '用逗号分隔标签'}
                  onChange={e => updateCard(idx, { tags: e.target.value })}
                />
              </Field>
            </div>
          ))}
        </div>
        {list.length < 12 && (
          <Button
            variant="ghost"
            size="sm"
            icon={<Plus />}
            disabled={busy}
            onClick={addCard}
            style={{ alignSelf: 'flex-start' }}
          >
            {en ? 'Add card' : '添加一张卡片'}
          </Button>
        )}
      </div>
    </Dialog>
  )
}

function WrongQuestionDraftDialog({
  payload,
  busy,
  en,
  onChange,
  onConfirm,
  onCancel,
}: {
  payload: Record<string, unknown>
  busy: boolean
  en: boolean
  onChange: (next: Record<string, unknown>) => void
  onConfirm: (cleaned: Record<string, unknown>) => void
  onCancel: () => void
}) {
  const content = typeof payload.content === 'string' ? payload.content : ''
  const knowledgePoint = typeof payload.knowledge_point === 'string' ? payload.knowledge_point : ''
  const answer = typeof payload.answer === 'string' ? payload.answer : ''
  const explanation = typeof payload.explanation === 'string' ? payload.explanation : ''
  const patch = (next: Record<string, unknown>) => onChange({ ...payload, ...next })
  const invalid = !content.trim()

  return (
    <Dialog
      open
      onOpenChange={open => !open && !busy && onCancel()}
      width={40}
      title={en ? 'Edit mistake draft' : '编辑错题草案'}
      description={en ? 'Review the question, answer, and explanation. Nothing is saved until you confirm.' : '请核对题目、答案与解析，只有确认后才会收入错题本。'}
      footerStart={
        <span className={s.writeGuard}>
          <ShieldCheck aria-hidden />
          {en ? 'Saved only after your confirmation.' : '只有用户确认后才允许写入。'}
        </span>
      }
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            {en ? 'Cancel' : '取消'}
          </Button>
          <Button
            variant="primary"
            loading={busy}
            disabled={invalid}
            onClick={() =>
              onConfirm({
                ...payload,
                content: content.trim(),
                knowledge_point: knowledgePoint.trim(),
                answer: answer.trim(),
                explanation: explanation.trim(),
              })
            }
          >
            {en ? 'Save edited draft' : '确认写入修改稿'}
          </Button>
        </>
      }
    >
      <div className={s.dialogFields}>
        <Field
          label={en ? 'Question' : '题目内容'}
          htmlFor="wq-content"
          error={invalid ? (en ? 'Question content is required' : '题目内容不能为空') : undefined}
        >
          <Textarea
            id="wq-content"
            reading
            autoGrow
            maxHeight={220}
            value={content}
            onChange={e => patch({ content: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Knowledge point' : '知识点'} optional htmlFor="wq-kp">
          <Input
            id="wq-kp"
            value={knowledgePoint}
            placeholder={en ? 'e.g. B+ tree secondary index' : '例如：InnoDB 二级索引'}
            onChange={e => patch({ knowledge_point: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Reference answer' : '参考答案'} optional htmlFor="wq-answer">
          <Textarea
            id="wq-answer"
            autoGrow
            maxHeight={180}
            value={answer}
            onChange={e => patch({ answer: e.target.value })}
          />
        </Field>
        <Field label={en ? 'Explanation / mistake analysis' : '解析与错因'} optional htmlFor="wq-explanation">
          <Textarea
            id="wq-explanation"
            reading
            autoGrow
            maxHeight={220}
            value={explanation}
            onChange={e => patch({ explanation: e.target.value })}
          />
        </Field>
      </div>
    </Dialog>
  )
}

export function ActionDraftCards({ drafts }: { drafts: ChatActionDraft[] }) {
  const en = useLocaleStore(st => st.locale) === 'en-US'
  const ctxQc = useContext(QueryClientContext)
  const qc = ctxQc ?? queryClient
  const title = en ? titleEn : titleZh
  const [changed, setChanged] = useState<Record<number, ChatActionDraft>>({})
  const [busyIds, setBusyIds] = useState<Set<number>>(() => new Set())
  const inFlightRef = useRef<Set<number>>(new Set())
  const stackRef = useRef<HTMLDivElement | null>(null)
  const [editing, setEditing] = useState<ChatActionDraft | null>(null)
  const [editorPayload, setEditorPayload] = useState<Record<string, unknown>>({})

  const resolved = drafts.map(d => changed[d.id] || d)
  if (!resolved.length) return null

  const setDraftBusy = (id: number, active: boolean) => {
    if (active) inFlightRef.current.add(id)
    else inFlightRef.current.delete(id)
    setBusyIds(prev => {
      const next = new Set(prev)
      if (active) next.add(id)
      else next.delete(id)
      return next
    })
  }

  const act = async (
    draft: ChatActionDraft,
    action: 'confirm' | 'dismiss',
    payload?: Record<string, unknown>,
  ) => {
    const updated = await decide(draft, action, payload)
    setChanged(previous => ({ ...previous, [draft.id]: updated }))
    return updated
  }

  const perform = async (
    draft: ChatActionDraft,
    action: 'confirm' | 'dismiss',
    payload?: Record<string, unknown>,
  ) => {
    if (inFlightRef.current.has(draft.id)) return
    setDraftBusy(draft.id, true)
    try {
      await act(draft, action, payload)
      if (action === 'confirm') {
        invalidateForIntent(qc, draft.intent)
        void syncEngine.syncAll()
        window.dispatchEvent(new CustomEvent('mx:draft-committed', { detail: { intent: draft.intent, count: 1 } }))
        toast.success(en ? 'Saved after confirmation' : '已按确认内容写入')
      }
      setEditing(prev => (prev?.id === draft.id ? null : prev))
      requestAnimationFrame(() => {
        const root = stackRef.current
        if (!root) return
        const nextBtn = root.querySelector<HTMLButtonElement>('[data-status="pending"] button:not(:disabled)')
        if (nextBtn) {
          nextBtn.focus({ preventScroll: true })
          return
        }
        const settledHead = root.querySelector<HTMLElement>(`[data-draft-id="${draft.id}"] header`)
        settledHead?.focus({ preventScroll: true })
      })
    } catch (e) {
      toast.error(e instanceof Error ? e.message : (en ? 'Could not update draft' : '草案操作失败'))
    } finally {
      setDraftBusy(draft.id, false)
    }
  }

  const openEdit = (draft: ChatActionDraft) => {
    if (inFlightRef.current.has(draft.id)) return
    setEditing(draft)
    setEditorPayload(draft.payload ?? {})
  }

  // Plans require a dated full-preview confirmation. They must NEVER
  // be included in the generic multi-draft one-click approval.
  const pending = resolved.filter(d => d.status === 'pending' && d.intent !== 'propose_study_plan')
  const anyPendingBusy = pending.some(d => busyIds.has(d.id))

  const confirmAll = async () => {
    const targets = pending.filter(item => !inFlightRef.current.has(item.id))
    if (!targets.length) return
    for (const item of targets) setDraftBusy(item.id, true)
    const confirmedIntents = new Set<ChatActionDraft['intent']>()
    let failed = 0
    try {
      for (const item of targets) {
        try {
          await act(item, 'confirm')
          confirmedIntents.add(item.intent)
        } catch {
          failed += 1
        } finally {
          setDraftBusy(item.id, false)
        }
      }
      if (confirmedIntents.size > 0) {
        for (const intent of confirmedIntents) invalidateForIntent(qc, intent)
        void syncEngine.syncAll()
        const primaryIntent = Array.from(confirmedIntents)[0]
        window.dispatchEvent(new CustomEvent('mx:draft-committed', { detail: { intent: primaryIntent, count: confirmedIntents.size } }))
      }
      if (failed === 0) {
        toast.success(en ? 'All pending drafts confirmed' : '已确认所有待写入草案')
      } else {
        toast.error(en ? 'Some drafts failed; review each one' : '部分草案写入失败，请逐条核对')
      }
    } finally {
      for (const item of targets) {
        if (inFlightRef.current.has(item.id)) setDraftBusy(item.id, false)
      }
    }
  }

  const editingBusy = editing ? busyIds.has(editing.id) : false

  return (
    <div ref={stackRef} className={s.stack} aria-label={en ? 'Write drafts' : '写入草案'}>
      {resolved.map(draft => draft.intent === 'propose_study_plan' ? (
        <PlanProposalCard key={draft.id} draft={draft} />
      ) : (
        <article key={draft.id} data-draft-id={draft.id} className={s.card} data-status={draft.status}>
          <header className={s.head} tabIndex={-1}>
            <span className={s.icon}>{draftIcon(draft.intent)}</span>
            <strong className={s.title}>{title[draft.intent] || draft.intent}</strong>
            {draft.tool_call_id.startsWith('auto_wrong:') && (
              <span className={s.sourceTag}>
                {en ? 'Found after the chat' : '对话后自动发现'}
              </span>
            )}
            <span className={s.headRight}>
              {draft.status !== 'pending' && (
                <span className={s.statusStamp} data-tone={draft.status}>
                  {draft.status === 'confirmed' && <Check aria-hidden />}
                  {draft.status === 'confirmed'
                    ? (en ? 'Saved' : '已写入')
                    : draft.status === 'dismissed'
                      ? (en ? 'Dismissed' : '已放弃')
                      : (en ? 'Expired' : '已过期')}
                </span>
              )}
            </span>
          </header>

          <DraftPreview draft={draft} en={en} />

          <div className={s.actionsCollapse} data-open={draft.status === 'pending' || undefined}>
            <div
              className={s.actionsInner}
              aria-hidden={draft.status !== 'pending' || undefined}
              ref={el => {
                if (el) (el as HTMLElement & { inert?: boolean }).inert = draft.status !== 'pending'
              }}
            >
              <div className={s.actions}>
                <SplitAction
                  tone="ink"
                  size="sm"
                  icon={<Check />}
                  label={en ? 'Confirm & save' : '确认写入'}
                  loading={busyIds.has(draft.id)}
                  onClick={() => void perform(draft, 'confirm')}
                  secondary={{
                    icon: <Pencil />,
                    ariaLabel: en ? 'Edit before saving' : '编辑后写入',
                    title: en ? 'Edit before saving' : '编辑后写入',
                    onClick: () => openEdit(draft),
                  }}
                />
                <Button
                  size="sm"
                  variant="editorial"
                  className={s.dismissBtn}
                  loading={busyIds.has(draft.id)}
                  onClick={() => void perform(draft, 'dismiss')}
                >
                  {en ? 'Dismiss' : '略过'}
                </Button>
              </div>
            </div>
          </div>
        </article>
      ))}
      {resolved.length > 1 && pending.length > 1 && (
        <div className={s.batchDock}>
          <GlassCapsule
            className={s.batchBar}
            magnetic={false}
            role="region"
            aria-label={en ? 'Batch confirm drafts' : '批量确认草案'}
          >
            <span className={s.batchHint}>
              {en ? `${pending.length} drafts awaiting confirmation` : `共 ${pending.length} 项待确认草案`}
            </span>
            <Button
              size="sm"
              variant="primary"
              className={s.batchConfirmBtn}
              icon={<Check />}
              loading={anyPendingBusy}
              onClick={() => void confirmAll()}
            >
              {en ? `Confirm all (${pending.length})` : `全部确认（${pending.length} 项）`}
            </Button>
          </GlassCapsule>
        </div>
      )}
      {editing && EXISTING_EDITOR.has(editing.intent) && (
        <WriteDraftDialog
          draft={{
            intent: editing.intent as AgentWriteIntent,
            draft: editorPayload,
            summary: title[editing.intent],
            requires_confirmation: true,
          } as AgentWriteDraftResponse}
          busy={editingBusy}
          onChange={next => setEditorPayload(next.draft)}
          onCancel={() => setEditing(null)}
          onConfirm={() => void perform(editing, 'confirm', editorPayload)}
        />
      )}
      {editing && editing.intent === 'create_review_cards' && (
        <ReviewCardsDraftDialog
          payload={editorPayload}
          busy={editingBusy}
          en={en}
          onChange={setEditorPayload}
          onCancel={() => setEditing(null)}
          onConfirm={cleaned => void perform(editing, 'confirm', cleaned)}
        />
      )}
      {editing && editing.intent === 'add_wrong_question' && (
        <WrongQuestionDraftDialog
          payload={editorPayload}
          busy={editingBusy}
          en={en}
          onChange={setEditorPayload}
          onCancel={() => setEditing(null)}
          onConfirm={cleaned => void perform(editing, 'confirm', cleaned)}
        />
      )}
    </div>
  )
}
