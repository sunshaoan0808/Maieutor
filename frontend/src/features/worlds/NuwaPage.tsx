import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { AlertCircle, ArrowUp, Feather, Loader2 } from 'lucide-react'
import { getApiErrorMessage } from '../../services/apiClient'
import { listWorlds, talkToNuwa, type World } from '../../services/worldsApi'
import styles from './NuwaPage.module.css'

interface NuwaMessage {
  id: string
  role: 'user' | 'nuwa'
  text: string
  changed?: string[]
}

type ContextState = 'checking' | 'ready' | 'missing'

const SUGGESTIONS = [
  { lead: '重塑', rest: '同伴性格', prompt: (npc: string) => `把${npc}的性格改得更严格，说话更短` },
  { lead: '编写', rest: '世界背景', prompt: () => '把世界背景写得更具体一些' },
  { lead: '定义', rest: '同伴关系', prompt: () => '定义三位同伴之间的关系' },
]

const CHANGED_LABELS: Record<string, string> = {
  npc_a: '同伴一',
  npc_b: '同伴二',
  npc_c: '同伴三',
  story: '世界背景',
  learner_profile: '学习者画像',
  name: '世界名称',
}

function changedLabel(field: string): string {
  return CHANGED_LABELS[field] ?? field
}

export default function NuwaPage({
  worldId,
  onWorldUpdated,
}: {
  worldId: number
  onWorldUpdated?: (world: World) => void
}) {
  const worldIdValid = Number.isFinite(worldId) && worldId > 0
  const [world, setWorld] = useState<World | null>(null)
  const [contextState, setContextState] = useState<ContextState>(worldIdValid ? 'checking' : 'missing')
  const [messages, setMessages] = useState<NuwaMessage[]>([])
  const [draft, setDraft] = useState('')
  const [expanded, setExpanded] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [failedMessage, setFailedMessage] = useState<string | null>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const messageSeq = useRef(0)

  useEffect(() => {
    let alive = true
    if (!worldIdValid) {
      setWorld(null)
      setContextState('missing')
      return () => { alive = false }
    }
    setContextState('checking')
    listWorlds()
      .then(data => {
        if (!alive) return
        const found = (Array.isArray(data?.worlds) ? data.worlds : [])
          .find(item => item.id === worldId) ?? null
        setWorld(found)
        setContextState(found ? 'ready' : 'missing')
      })
      .catch(() => {
        if (!alive) return
        // 无法确认世界是否存在时不阻塞输入，发送时由接口返回真实错误
        setWorld(null)
        setContextState('ready')
      })
    return () => { alive = false }
  }, [worldId, worldIdValid])

  useEffect(() => {
    if (expanded) textareaRef.current?.focus()
  }, [expanded])

  const nextId = () => {
    messageSeq.current += 1
    return `nuwa-${messageSeq.current}`
  }

  const noWorld = contextState === 'missing'
  const canSend = contextState === 'ready' && !sending && draft.trim().length > 0

  const leadCompanion = world?.companions?.find(item => item.slot === 'npc_a')?.name?.trim() || '同伴'

  const applySuggestion = (prompt: string) => {
    setDraft(prompt)
    setExpanded(true)
    setError(null)
    setFailedMessage(null)
  }

  const send = async (raw: string, options?: { echo?: boolean }) => {
    const text = raw.trim()
    if (!text || sending || contextState !== 'ready') return
    const echo = options?.echo !== false
    setError(null)
    setFailedMessage(null)
    if (echo) {
      setMessages(prev => [...prev, { id: nextId(), role: 'user', text }])
    }
    setDraft('')
    setSending(true)
    try {
      const result = await talkToNuwa(worldId, text)
      setMessages(prev => [
        ...prev,
        {
          id: nextId(),
          role: 'nuwa',
          text: result?.reply ?? '',
          changed: Array.isArray(result?.changed) ? result.changed : [],
        },
      ])
      if (result?.world) {
        setWorld(result.world)
        onWorldUpdated?.(result.world)
      }
    } catch (err) {
      setError(getApiErrorMessage(err, '女娲暂时没能回应，请稍后再试'))
      setFailedMessage(text)
    } finally {
      setSending(false)
    }
  }

  const retry = () => {
    if (!failedMessage || sending) return
    void send(failedMessage, { echo: false })
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== 'Enter' || event.shiftKey) return
    if (event.nativeEvent.isComposing) return
    event.preventDefault()
    if (canSend) void send(draft)
  }

  return (
    <div className={styles.page}>
      <main className={styles.thread}>
        <section className={styles.hero} aria-label="女娲">
          <h1 className={styles.title}>
            <span className={styles.titleSerif}>女娲</span>：
          </h1>
          <p className={styles.lead}>
            用一句话告诉<em>女娲</em>你想改什么。她只会动你提到的那部分设定，
            并在回复末尾说明<em>改了哪里</em>。
          </p>
          {world ? (
            <p className={styles.worldHint}>
              正在修改
              <span className={styles.worldHintName}>{world.name}</span>
            </p>
          ) : null}
          <div className={styles.chips} aria-label="建议指令">
            {SUGGESTIONS.map(item => (
              <button
                key={item.rest}
                type="button"
                className={styles.chip}
                onClick={() => applySuggestion(item.prompt(leadCompanion))}
              >
                <span className={styles.chipLead}>{item.lead}</span>
                <span>{item.rest}</span>
              </button>
            ))}
          </div>
        </section>

        <section className={styles.messages} role="log" aria-live="polite" aria-label="对话记录">
          {messages.map(message => (
            <article
              key={message.id}
              className={`${styles.message} ${message.role === 'user' ? styles.messageUser : styles.messageNuwa}`}
              data-role={message.role}
            >
              <span className={styles.messageLabel}>
                {message.role === 'user' ? '你' : <em className={styles.titleSerif}>女娲</em>}
              </span>
              <div className={styles.bubble}>
                <p className={styles.messageText}>{message.text}</p>
                {message.role === 'nuwa' ? (
                  <div className={styles.changedRow}>
                    <span className={styles.changedLabel}>本轮改动</span>
                    {(message.changed ?? []).length > 0 ? (
                      <ul className={styles.changedList}>
                        {(message.changed ?? []).map(field => (
                          <li key={field} className={styles.changedChip}>
                            {changedLabel(field)}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <span className={styles.changedEmpty}>没有设定被修改</span>
                    )}
                  </div>
                ) : null}
              </div>
            </article>
          ))}
          {sending ? (
            <article
              className={`${styles.message} ${styles.messageNuwa}`}
              data-role="nuwa"
              data-pending="true"
              aria-busy="true"
            >
              <span className={styles.messageLabel}>
                <em className={styles.titleSerif}>女娲</em>
              </span>
              <div className={styles.bubble}>
                <p className={styles.messageText}>正在翻阅设定……</p>
              </div>
            </article>
          ) : null}
        </section>
      </main>

      <footer className={styles.composerDock}>
        {error && failedMessage ? (
          <div className={styles.errorBar} role="alert">
            <AlertCircle size={15} aria-hidden="true" />
            <span className={styles.errorText}>发送失败：{error}</span>
            <button
              type="button"
              className={styles.retryButton}
              onClick={retry}
              disabled={sending}
            >
              重试
            </button>
          </div>
        ) : null}

        {noWorld ? (
          <p className={styles.noWorld} role="status">
            还没有可修改的世界，先去「世界」页新建一个。
          </p>
        ) : null}

        <form
          className={expanded ? `${styles.composer}` : `${styles.composer} ${styles.composerCollapsed}`}
          onSubmit={event => {
            event.preventDefault()
            void send(draft)
          }}
        >
          {expanded ? (
            <>
              <textarea
                ref={textareaRef}
                className={styles.composerInput}
                aria-label="给女娲的消息"
                rows={2}
                placeholder="用一句话告诉女娲想改什么…"
                value={draft}
                onChange={event => setDraft(event.target.value)}
                onKeyDown={handleKeyDown}
                disabled={noWorld}
              />
              <button
                type="submit"
                className={styles.sendButton}
                aria-label="发送"
                disabled={!canSend}
              >
                {sending
                  ? <Loader2 className={styles.spinner} size={15} aria-hidden="true" />
                  : <ArrowUp size={15} aria-hidden="true" />}
                {sending ? '正在修改…' : '发送'}
              </button>
            </>
          ) : (
            <button
              type="button"
              className={styles.openButton}
              aria-label="打开输入"
              onClick={() => setExpanded(true)}
            >
              <Feather size={18} aria-hidden="true" />
            </button>
          )}
        </form>
      </footer>
    </div>
  )
}
