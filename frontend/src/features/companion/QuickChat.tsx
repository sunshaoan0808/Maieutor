import { useShell } from '../../app/shell/shellStore'
import { apiFetch } from '../../services/apiClient'
import type { CoachPracticeFeedback } from '../coach/PracticeFeedback'
import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { useQuery } from '@tanstack/react-query'
import { qk } from '../../app/queryClient'
import { getCurrentStudySession } from '../../services/studySessionApi'
import { getLocale } from '../../i18n'
import { useNavigate } from 'react-router-dom'
import { Maximize2, X } from 'lucide-react'
import { Badge, IconButton } from '../../ui'
import { listConversations } from '../../services/conversationApi'
import { getConversationPath } from '../../services/conversationRoute'
import { CoachTurn, UserTurn } from '../coach/Turns'
import { Composer, type ComposerHandle } from '../coach/Composer'
import { AddQuestionSet } from '../coach/QuestionSetCard'
import { CoachBreakNotice } from '../coach/CoachBreakNotice'
import { CoachNextAction } from './CoachNextAction'
import { WriteDraftDialog } from '../coach/WriteDraftDialog'
import { useChatController } from '../coach/useChatController'
import { localDay } from '../today/useTodayData'
import { formatMonthDay } from '../../lib/dates'
import { trf } from '../../i18n'
import { useCompanion } from './companionStore'
import s from './companion.module.css'

/** Today's quick chat continues in one conversation, which also shows up under 教练对话. */
const todayKey = (userId: number) => `mx_quickchat:${userId}:${localDay()}`

function readToday(userId: number): number | null {
  try {
    const id = Number(localStorage.getItem(todayKey(userId)))
    return Number.isSafeInteger(id) && id > 0 ? id : null
  } catch { return null }
}

function rememberToday(userId: number, id: number | null) {
  try {
    if (id) localStorage.setItem(todayKey(userId), String(id))
    else localStorage.removeItem(todayKey(userId))
  } catch { /* the chat still works, it just will not resume */ }
}

export function quickChatTitle(d = new Date()) {
  return trf('随手问 · {0}', [formatMonthDay(localDay(d))])
}

export function QuickChat({ userId, style, onBusy, onClose }: {
  userId: number
  style: CSSProperties
  onBusy: (busy: boolean) => void
  onClose: () => void
}) {
  const navigate = useNavigate()
  const [conversationId, setConversationId] = useState<number | null>(() => readToday(userId))
  const activeStudy = useQuery({ queryKey: qk.currentStudySession, queryFn: getCurrentStudySession, refetchOnWindowFocus: true, refetchInterval: 60_000 })
  const sessionId = activeStudy.data?.session?.id
  const detachKey = sessionId ? `mnemox.study-detach:${userId}:${sessionId}:${conversationId ?? 'quick-new'}` : null
  const [detachedKey, setDetachedKey] = useState<string | null>(null)
  const detached = !!detachKey && (detachedKey === detachKey || (conversationId !== null && sessionStorage.getItem(detachKey) === '1'))
  const en = getLocale() === 'en-US'
  const practice = useQuery({
    queryKey: ['coach', 'practice-feedback', conversationId],
    queryFn: () => apiFetch<CoachPracticeFeedback[]>(`/api/learner-model/practice-feedback?conversation_id=${conversationId}`),
    enabled: !!conversationId,
  })
  // Another device may already have started today's quick chat: find it by its title before the first send.
  const [resolving, setResolving] = useState(conversationId === null)
  const context = useCompanion(st => st.context)
  const setContext = useCompanion(st => st.setContext)
  const composerRef = useRef<ComposerHandle>(null)
  const body = useRef<HTMLDivElement>(null)
  const chat = useChatController(conversationId, {
    embedded: true,
    newTitle: quickChatTitle(),
    onConversationCreated: id => { rememberToday(userId, id); setConversationId(id) },
    onConversationMissing: () => { rememberToday(userId, null); setConversationId(null) },
  })

  useEffect(() => {
    if (!resolving) return
    let cancelled = false
    const title = quickChatTitle()
    listConversations({ search: title })
      .then(list => {
        if (cancelled) return
        const today = list.filter(c => c.title === title).sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1))[0]
        if (today) { rememberToday(userId, today.id); setConversationId(today.id) }
      })
      .catch(() => { /* a new conversation will be started on the first question */ })
      .finally(() => { if (!cancelled) setResolving(false) })
    return () => { cancelled = true }
  }, [resolving, userId])
  useEffect(() => { onBusy(chat.busy) }, [chat.busy, onBusy])
  useEffect(() => () => onBusy(false), [onBusy])
  useEffect(() => {
    const el = body.current
    if (el) el.scrollTop = el.scrollHeight
  }, [chat.messages.length, chat.streaming])

  const lastAssistant = chat.messages.map(m => m.role).lastIndexOf('assistant')

  return (
    <section
      className={s.panel}
      style={style}
      role="dialog"
      aria-label="和教练聊天"
      onKeyDown={e => {
        if (e.key === 'Escape' && !e.defaultPrevented && !chat.writeDraft) {
          e.preventDefault()
          onClose()
        }
      }}
    >
      <header className={s.panelHead}>
        <span className={s.miniOrb} aria-hidden />
        <span className={s.panelTitle}>
          <strong>教练 <Badge>AI</Badge></strong>
          <span>随手问，记录会保存在“教练对话”里</span>
        </span>
        <IconButton
          label="在完整页面打开"
          size="sm"
          onClick={() => {
            onClose()
            navigate(conversationId ? getConversationPath(conversationId) : '/')
          }}
        >
          <Maximize2 />
        </IconButton>
        <IconButton label="收起" size="sm" onClick={onClose}>
          <X />
        </IconButton>
      </header>

      <CoachNextAction userId={userId} onClose={onClose} />
      <div className={s.panelBody} ref={body} aria-live="polite" aria-busy={chat.busy || resolving}>
        <CoachBreakNotice userId={userId} />
        {chat.messages.length === 0 && !chat.busy ? (
          <p className={s.panelEmpty}>
            {resolving ? '正在查找今天的随手问…' : chat.loadingConversation ? '正在打开今天的对话…' : '想问什么都可以。我会结合你的资料、笔记和学习记录来回答。'}
          </p>
        ) : (
          chat.messages.map((m, i) =>
            m.role === 'user' ? (
              <UserTurn key={i} message={m} />
            ) : (
              <CoachTurn
                key={m.id ?? i}
                questionSets={m.id ? {
                  userId, messageId: m.id, blocks: m.ui_blocks,
                  onAppend: (text, source) => composerRef.current?.appendDraft(text, source) ?? false,
                } : undefined}
                practiceFeedback={m.turn_id ? practice.data?.filter(row => row.turn_id === m.turn_id) : undefined}
                content={m.content}
                status={m.status}
                failure={m.failure}
                runId={m.turn_id}
                conversationId={conversationId}
                onResumed={chat.refreshConversation}
                onConnectAI={() => useShell.getState().openSettings('ai')}
                onRegenerate={m.failure && !chat.busy ? () => void chat.regenerate(i) : undefined}
                last={i === lastAssistant && !chat.busy}
                context={m.process?.length ? { memories: [], notes: [], web: [], materials: [], process: m.process,
                  execution: m.execution, drafts: m.drafts || [], stopReason: m.stop_reason }
                  : i === lastAssistant && !chat.busy ? chat.turn : undefined}
              />
            ),
          )
        )}
        {chat.busy && <CoachTurn content={chat.streaming} streaming context={chat.turn}
          runId={chat.turn.execution?.runId} conversationId={conversationId} />}
      </div>

      <footer className={s.panelFoot}>
        {sessionId && !detached && <span className={s.chip} role="status">
          <span>{en
            ? `Studying: ${activeStudy.data?.task?.title ?? ''} · ${Math.floor((activeStudy.data?.elapsed_seconds ?? 0) / 60)} min`
            : `正在学：${activeStudy.data?.task?.title ?? ''} · ${Math.floor((activeStudy.data?.elapsed_seconds ?? 0) / 60)} 分钟`}</span>
          <button type="button" aria-label={en ? "Don't count this chat toward the session" : '这次对话不计入这段学习'} onClick={() => {
            if (!detachKey) return
            if (conversationId !== null) sessionStorage.setItem(detachKey, '1')
            setDetachedKey(detachKey)
          }}><X /></button>
        </span>}
        {conversationId && chat.questionSetsAvailable && !chat.busy && !chat.writeBusy && (
          <AddQuestionSet key={conversationId} conversationId={conversationId} refresh={chat.refreshConversation} />
        )}
        <Composer
          ref={composerRef}
          userId={userId}
          conversationId={conversationId}
          compact
          busy={chat.busy || chat.writeBusy || chat.loadingConversation || resolving}
          streaming={chat.busy}
          placeholder={context ? '关于这一条，想问什么？' : '问教练一个问题…'}
          context={context ? { label: context, onRemove: () => setContext(null), removeLabel: '不带上这一条' } : null}
          onStop={chat.stop}
          onSubmit={async v => {
            const sent = await chat.sendDraft(context ? `关于「${context}」：${v.text}` : v.text, {
              excludeStudySession: detached,
              ...(v.images.length ? { images: v.images } : {}),
              ...(v.providerName ? { providerName: v.providerName, model: v.model } : {}),
              ...(v.skillId ? { skillId: v.skillId } : {}),
            })
            if (sent && context) setContext(null)
            return sent
          }}
        />
      </footer>

      <WriteDraftDialog
        draft={chat.writeDraft}
        busy={chat.writeBusy}
        onChange={chat.setWriteDraft}
        onCancel={chat.cancelWrite}
        onConfirm={() => chat.writeDraft && void chat.confirmWrite(chat.writeDraft)}
      />
    </section>
  )
}
