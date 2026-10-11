import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowUp, Maximize2, Square, X } from 'lucide-react'
import { Button, IconButton } from '../../ui'
import { listConversations } from '../../services/conversationApi'
import { getConversationPath } from '../../services/conversationRoute'
import { CoachTurn, UserTurn } from '../coach/Turns'
import { WriteDraftDialog } from '../coach/WriteDraftDialog'
import { useChatController } from '../coach/useChatController'
import { localDay } from '../today/useTodayData'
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
  return `随手问 · ${d.getMonth() + 1}月${d.getDate()}日`
}

export function QuickChat({ userId, style, onBusy, onClose }: {
  userId: number
  style: CSSProperties
  onBusy: (busy: boolean) => void
  onClose: () => void
}) {
  const navigate = useNavigate()
  const [conversationId, setConversationId] = useState<number | null>(() => readToday(userId))
  // Another device may already have started today's quick chat: find it by its title before the first send.
  const [resolving, setResolving] = useState(conversationId === null)
  const context = useCompanion(st => st.context)
  const setContext = useCompanion(st => st.setContext)
  const [text, setText] = useState('')
  const input = useRef<HTMLTextAreaElement>(null)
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
  useEffect(() => { input.current?.focus() }, [])
  useEffect(() => {
    const el = body.current
    if (el) el.scrollTop = el.scrollHeight
  }, [chat.messages.length, chat.streaming])

  const send = async () => {
    const question = text.trim()
    if (!question || chat.busy || resolving) return
    // The chip is consumed by the question it was attached to.
    const sent = await chat.send(context ? `关于「${context}」：${question}` : question)
    if (sent) {
      setText('')
      if (input.current) input.current.style.height = 'auto'
      if (context) setContext(null)
    }
  }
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
          <strong>教练</strong>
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

      <div className={s.panelBody} ref={body} aria-live="polite" aria-busy={chat.busy || resolving}>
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
                key={i}
                content={m.content}
                status={m.status}
                last={i === lastAssistant && !chat.busy}
                context={i === lastAssistant && !chat.busy ? chat.turn : undefined}
              />
            ),
          )
        )}
        {chat.busy && <CoachTurn content={chat.streaming} streaming />}
      </div>

      <footer className={s.panelFoot}>
        {context && (
          <span className={s.chip}>
            <span>@{context}</span>
            <button type="button" aria-label="不带上这一条" onClick={() => setContext(null)}>
              <X />
            </button>
          </span>
        )}
        <div className={s.inputRow}>
          <textarea
            ref={input}
            className={s.input}
            rows={1}
            aria-label="问教练"
            placeholder={context ? '关于这一条，想问什么？' : '问教练一个问题…'}
            value={text}
            onChange={e => {
              setText(e.target.value)
              // Grow with the question, up to the CSS max-height.
              e.target.style.height = 'auto'
              e.target.style.height = `${e.target.scrollHeight}px`
            }}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void send()
              }
            }}
          />
          {chat.busy ? (
            <IconButton label="停止生成" onClick={chat.stop}>
              <Square />
            </IconButton>
          ) : (
            <Button variant="primary" icon={<ArrowUp />} aria-label="发送" disabled={!text.trim() || chat.writeBusy || resolving} onClick={() => void send()} />
          )}
        </div>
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
