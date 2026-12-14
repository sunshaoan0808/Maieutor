import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowUp, Check, Layers, Lightbulb, Loader2, MessageCircleQuestion, Plus, Sparkles, Square, Trash2, X } from 'lucide-react'
import { tr } from '../../i18n'
import {
  askSideThreadStream,
  convertSideThreadToAnki,
  deleteSideThread,
  settleSideThread,
  type SideThreadItem,
} from '../../services/sideThreadsApi'
import { fetchStuckHints, type StuckHint } from '../../services/stuckHintsApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { Badge, Button, IconButton, toast } from '../../ui'
import { Prose } from '../../ui/Prose'
import { createStreamTextSmoother } from './streamSmoother'
import s from './sideThread.module.css'

interface SideThreadDrawerProps {
  open: boolean
  active: SideThreadItem | null
  chapterId?: number
  threads: SideThreadItem[]
  onSelect: (thread: SideThreadItem) => void
  onUpdated: (thread: SideThreadItem) => void
  onDeleted: (threadId: number) => void
  onClose: () => void
  onAnkiCreated?: () => void
  embedded?: boolean
  onCreateQuick?: (term: string) => Promise<void>
}

const QUICK_PROMPTS = [
  '用大白话讲清这个概念的核心含义',
  '举一个具体直觉例子帮我理解',
  '它和容易混淆的相关概念有什么区别？',
]

export function SideThreadDrawer({
  open,
  active,
  chapterId,
  threads,
  onSelect,
  onUpdated,
  onDeleted,
  onClose,
  onAnkiCreated,
  embedded = false,
  onCreateQuick,
}: SideThreadDrawerProps) {
  const [question, setQuestion] = useState('')
  const [newTerm, setNewTerm] = useState('')
  const [creating, setCreating] = useState(false)
  const [creatingNew, setCreatingNew] = useState(false)
  const [sending, setSending] = useState(false)
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null)
  const [streamingReply, setStreamingReply] = useState('')
  const [settling, setSettling] = useState(false)
  const [converting, setConverting] = useState(false)
  const [showList, setShowList] = useState(false)
  const [stuckOpen, setStuckOpen] = useState(false)
  const [stuckLoading, setStuckLoading] = useState(false)
  const [stuckHints, setStuckHints] = useState<StuckHint[]>([])
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const inputRef = useRef<HTMLTextAreaElement | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    return () => {
      abortRef.current?.abort()
      abortRef.current = null
      setPendingQuestion(null)
      setStreamingReply('')
      setSending(false)
    }
  }, [active?.id])

  useEffect(() => {
    if (open && active && !sending) {
      requestAnimationFrame(() => inputRef.current?.focus())
    }
  }, [open, active?.id])

  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [active?.messages.length, active?.resolution_summary, pendingQuestion, streamingReply, sending, settling])

  useLayoutEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.style.height = 'auto'
    const style = window.getComputedStyle(el)
    const parsedLineHeight = parseFloat(style.lineHeight)
    const lineHeight = Number.isFinite(parsedLineHeight) && parsedLineHeight > 0 ? parsedLineHeight : 20
    const paddingY = (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0)
    const borderY = (parseFloat(style.borderTopWidth) || 0) + (parseFloat(style.borderBottomWidth) || 0)
    const maxHeight = Math.ceil(lineHeight * 3 + paddingY + borderY)
    if (el.scrollHeight > 0) {
      el.style.height = `${Math.min(el.scrollHeight, maxHeight)}px`
      el.style.overflowY = el.scrollHeight > maxHeight ? 'auto' : 'hidden'
    } else {
      el.style.overflowY = 'hidden'
    }
  }, [question, active?.id, open])

  if (!open) return null

  const sendQuestion = async (raw?: string) => {
    if (!active || sending) return
    const text = (raw ?? question).trim()
    if (!text) return
    const controller = new AbortController()
    abortRef.current = controller
    setSending(true)
    setPendingQuestion(text)
    setStreamingReply('')
    if (!raw) setQuestion('')

    let acc = ''
    let persistedThread: SideThreadItem | null = null
    let settled = false
    const smoother = createStreamTextSmoother({
      onEmit: delta => {
        if (settled || controller.signal.aborted) return
        acc += delta
        setStreamingReply(acc)
      },
    })

    const cleanupIfCurrent = () => {
      if (abortRef.current === controller) {
        abortRef.current = null
        setSending(false)
        setPendingQuestion(null)
        setStreamingReply('')
      }
    }

    try {
      await askSideThreadStream(
        active.id,
        { question: text, prefer_fast: true },
        {
          signal: controller.signal,
          onChunk: chunk => {
            if (!settled && !controller.signal.aborted) {
              smoother.push(chunk)
            }
          },
          onThread: thread => {
            persistedThread = thread
          },
          onDone: () => {
            if (settled) return
            // Flush buffered smoother chunks before marking settled so no tail text is dropped.
            smoother.flush()
            settled = true
            if (persistedThread) {
              onUpdated(persistedThread)
            }
            cleanupIfCurrent()
          },
          onError: message => {
            if (settled) return
            smoother.reset()
            settled = true
            if (controller.signal.aborted) {
              if (!raw && !acc) setQuestion(text)
              toast.info(tr('已停止生成'))
            } else {
              if (!raw && !acc) setQuestion(text)
              toast.error(message || tr('临时追问未能得到回复，请检查模型设置'))
            }
            cleanupIfCurrent()
          },
        },
      )
    } catch (error) {
      smoother.reset()
      if (!raw && !acc) setQuestion(text)
      toast.error(getApiErrorMessage(error, '临时追问未能得到回复，请检查模型设置'))
      cleanupIfCurrent()
    }
  }

  const handleSettle = async (status: 'resolved' | 'needs_review') => {
    if (!active || settling) return
    setSettling(true)
    try {
      const updated = await settleSideThread(active.id, {
        status,
        inject_main_context: active.inject_main_context,
      })
      onUpdated(updated)
      toast.success(
        status === 'needs_review'
          ? '已沉淀为复习盲点，教练和记忆卡页会提醒你巩固'
          : '已整理摘要并记录给教练',
      )
    } catch (error) {
      toast.error(getApiErrorMessage(error, '整理摘要失败'))
    } finally {
      setSettling(false)
    }
  }

  const handleToAnki = async () => {
    if (!active || converting) return
    setConverting(true)
    try {
      const res = await convertSideThreadToAnki(active.id)
      onUpdated(res.thread)
      onAnkiCreated?.()
      toast.success(res.created ? '已生成 Anki 记忆卡' : '该概念已关联记忆卡')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '生成记忆卡失败'))
    } finally {
      setConverting(false)
    }
  }

  const handleDelete = async () => {
    if (!active) return
    try {
      await deleteSideThread(active.id)
      onDeleted(active.id)
      toast.success('已删除这条临时追问')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '删除失败'))
    }
  }

  const toggleStuckHints = async () => {
    if (chapterId == null || stuckLoading) return
    if (stuckOpen) {
      setStuckOpen(false)
      return
    }
    setStuckLoading(true)
    try {
      const res = await fetchStuckHints(chapterId)
      setStuckHints(res.hints)
      setStuckOpen(true)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '锦囊生成失败，请再点一次'))
    } finally {
      setStuckLoading(false)
    }
  }

  const applyStuckHint = (starter: string) => {
    setQuestion(starter)
    requestAnimationFrame(() => {
      const el = inputRef.current
      if (!el) return
      el.focus()
      const pos = el.value.length
      el.setSelectionRange(pos, pos)
    })
  }

  const submitQuickCreate = async () => {
    const clean = newTerm.trim()
    if (!clean || !onCreateQuick || creating) return
    setCreating(true)
    try {
      await onCreateQuick(clean)
      setNewTerm('')
      setCreatingNew(false)
      setShowList(false)
    } finally {
      setCreating(false)
    }
  }

  return (
    <section className={embedded ? s.embedded : s.drawer} aria-label={tr('临时概念追问小窗')}>
      <header className={s.head}>
        <div className={s.headLeft}>
          <MessageCircleQuestion size={15} className={s.headIcon} aria-hidden />
          <div className={s.headTitles}>
            <strong>{creatingNew ? tr('发起新追问') : active ? active.term : tr('临时追问')}</strong>
            <span>{tr('独立分支 · 不占用主线聊天记录')}</span>
          </div>
        </div>
        <div className={s.headActions}>
          {onCreateQuick && active && !creatingNew && (
            <button
              type="button"
              className={s.listToggle}
              onClick={() => {
                setCreatingNew(true)
                setShowList(false)
              }}
            >
              <Plus size={12} aria-hidden /> {tr('新追问')}
            </button>
          )}
          {threads.length > 1 && (
            <button
              type="button"
              className={s.listToggle}
              onClick={() => {
                setCreatingNew(false)
                setShowList(v => !v)
              }}
            >
              {showList ? tr('返回小窗') : `${tr('记录')} (${threads.length})`}
            </button>
          )}
          {active && !creatingNew && (
            <IconButton label={tr('删除临时追问')} size="sm" onClick={() => void handleDelete()}>
              <Trash2 size={14} />
            </IconButton>
          )}
          {!embedded && (
            <IconButton label={tr('关闭临时追问')} size="sm" onClick={onClose}>
              <X size={15} />
            </IconButton>
          )}
        </div>
      </header>

      {showList ? (
        <div className={s.listBody}>
          {threads.map(item => (
            <button
              key={item.id}
              type="button"
              className={active?.id === item.id ? `${s.listRow} ${s.listRowActive}` : s.listRow}
              onClick={() => {
                onSelect(item)
                setShowList(false)
                setCreatingNew(false)
              }}
            >
              <div className={s.listRowTop}>
                <strong>{item.term}</strong>
                <Badge tone={item.status === 'needs_review' ? 'warning' : item.status === 'resolved' ? 'success' : 'neutral'}>
                  {item.status === 'needs_review' ? tr('待巩固') : item.status === 'resolved' ? tr('已理清') : tr('追问中')}
                </Badge>
              </div>
              {item.resolution_summary && <p>{item.resolution_summary}</p>}
            </button>
          ))}
        </div>
      ) : !active || creatingNew ? (
        <div className={s.empty}>
          <p>{tr('选中对话/原文里的名词，或直接输入想临时弄懂的概念，不会打断主线聊天。')}</p>
          {onCreateQuick && (
            <form
              className={s.quickCreateForm}
              onSubmit={e => {
                e.preventDefault()
                void submitQuickCreate()
              }}
            >
              <input
                type="text"
                className={s.input}
                placeholder={tr('输入想临时追问的概念或问题…')}
                value={newTerm}
                disabled={creating}
                autoFocus
                onChange={e => setNewTerm(e.target.value)}
              />
              <button
                type="submit"
                className={s.sendBtn}
                disabled={creating || !newTerm.trim()}
                aria-label={tr('开始临时追问')}
              >
                <ArrowUp size={15} aria-hidden />
              </button>
            </form>
          )}
          {creatingNew && active && (
            <Button size="sm" variant="ghost" onClick={() => setCreatingNew(false)}>
              {tr('返回当前追问')}
            </Button>
          )}
        </div>
      ) : (
        <>
          {active.source_excerpt && (
            <div className={s.excerpt}>
              <span>{tr('原文背景')}</span>
              <p>{active.source_excerpt}</p>
            </div>
          )}

          <div className={s.body} ref={scrollRef}>
            {active.messages.length === 0 && !sending && !pendingQuestion && (
              <div className={s.starters}>
                <p>{tr('选一个快捷追问，或直接输入你卡住的点：')}</p>
                <div className={s.starterList}>
                  {QUICK_PROMPTS.map(prompt => (
                    <button
                      key={prompt}
                      type="button"
                      className={s.starterBtn}
                      onClick={() => void sendQuestion(`${prompt}（关于「${active.term}」）`)}
                    >
                      {tr(prompt)}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {active.messages.map((m, idx) => (
              <div key={idx} className={m.role === 'user' ? s.msgUser : s.msgAssistant}>
                {m.role === 'user' ? <p>{m.content}</p> : <Prose>{m.content}</Prose>}
              </div>
            ))}

            {pendingQuestion && (
              <div className={s.msgUser}>
                <p>{pendingQuestion}</p>
              </div>
            )}

            {sending && (
              <div className={s.msgAssistant} role="status">
                {streamingReply ? (
                  <Prose streaming>{streamingReply}</Prose>
                ) : (
                  <div className={s.thinkingRow}>
                    <Loader2 size={14} className={s.spinner} aria-hidden />
                    <span>{tr('正在思考并生成回答…')}</span>
                  </div>
                )}
              </div>
            )}

            {settling && (
              <div className={s.thinkingBanner} role="status">
                <Loader2 size={13} className={s.spinner} aria-hidden />
                <span>{tr('正在提炼核心痛点与记忆卡…')}</span>
              </div>
            )}

            {active.resolution_summary && (
              <div className={s.summaryCard}>
                <div className={s.summaryTop}>
                  <span className={s.summaryTitle}>
                    <Sparkles size={13} aria-hidden />
                    {tr('已沉淀摘要')}
                  </span>
                  <Badge tone={active.status === 'needs_review' ? 'warning' : 'success'}>
                    {active.status === 'needs_review' ? tr('待巩固') : tr('已理清')}
                  </Badge>
                </div>
                {active.confusion_point && (
                  <p className={s.summaryLine}><strong>{tr('原卡点：')}</strong>{active.confusion_point}</p>
                )}
                <p className={s.summaryLine}><strong>{tr('核心结论：')}</strong>{active.resolution_summary}</p>
                {active.review_prompt && (
                  <p className={s.summaryLine}><strong>{tr('复习抽查：')}</strong>{active.review_prompt}</p>
                )}
                {active.review_answer && (
                  <p className={`${s.summaryLine} ${s.summaryAnswer}`}>
                    <strong>{tr('参考答案与原因：')}</strong>
                    {'\n'}
                    {active.review_answer}
                  </p>
                )}
                <div className={s.summaryActions}>
                  {active.anki_card_id ? (
                    <span className={s.ankiDone}>
                      <Check size={13} aria-hidden />
                      {tr('已制成 Anki 记忆卡')}
                    </span>
                  ) : (
                    <Button size="sm" variant="secondary" icon={<Layers />} loading={converting} onClick={() => void handleToAnki()}>
                      {tr('一键制成记忆卡')}
                    </Button>
                  )}
                </div>
              </div>
            )}
          </div>

          <footer className={s.foot}>
            {chapterId != null && (
              <div className={s.stuckBar}>
                <button
                  type="button"
                  className={s.stuckToggle}
                  disabled={stuckLoading}
                  aria-expanded={stuckOpen}
                  onClick={() => void toggleStuckHints()}
                >
                  {stuckLoading ? (
                    <Loader2 size={12} className={s.spinner} aria-hidden />
                  ) : (
                    <Lightbulb size={12} aria-hidden />
                  )}
                  {stuckOpen ? tr('收起主意') : tr('卡住了，给我三条主意')}
                </button>
                {stuckOpen && stuckHints.length > 0 && (
                  <div className={s.stuckList}>
                    {stuckHints.map((hint, idx) => (
                      <button
                        key={`${hint.title}-${idx}`}
                        type="button"
                        className={s.stuckCard}
                        onClick={() => applyStuckHint(hint.starter)}
                      >
                        <span className={s.stuckTitle}>{tr(hint.title)}</span>
                        <span className={s.stuckWhy}>{hint.why}</span>
                        <span className={s.stuckStarter}>「{hint.starter}」</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            {active.messages.length > 0 && active.status === 'open' && (
              <div className={s.settleBar}>
                <Button
                  size="sm"
                  variant="soft"
                  loading={settling}
                  onClick={() => void handleSettle('resolved')}
                >
                  {tr('懂了，整理沉淀')}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  loading={settling}
                  onClick={() => void handleSettle('needs_review')}
                >
                  {tr('还需巩固 · 加入复习盲点')}
                </Button>
              </div>
            )}

            <form
              className={s.inputRow}
              onSubmit={e => {
                e.preventDefault()
                void sendQuestion()
              }}
            >
              <textarea
                ref={inputRef}
                rows={1}
                className={s.textarea}
                placeholder={tr('继续追问这个概念，不影响主线…')}
                value={question}
                disabled={sending}
                onChange={e => setQuestion(e.target.value)}
                onKeyDown={e => {
                  if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                    e.preventDefault()
                    void sendQuestion()
                  }
                }}
              />
              {sending ? (
                <button
                  type="button"
                  className={s.stopBtn}
                  onClick={() => abortRef.current?.abort()}
                  aria-label={tr('停止生成')}
                >
                  <Square size={12} fill="currentColor" aria-hidden />
                </button>
              ) : (
                <button
                  type="submit"
                  className={s.sendBtn}
                  disabled={!question.trim()}
                  aria-label={tr('发送临时追问')}
                >
                  <ArrowUp size={15} aria-hidden />
                </button>
              )}
            </form>
          </footer>
        </>
      )}
    </section>
  )
}
