import { memo, useRef, useState } from 'react'
import { useShell } from '../../app/shell/shellStore'
import { tr } from '../../i18n'
import { useNavigate } from 'react-router-dom'
import { Brain, Check, Copy, FileInput, FileText, GitBranch, Globe, Library, MessageCircleQuestion, NotebookPen, Pencil, RefreshCw, X } from 'lucide-react'
import { Badge, BrandMark, Button, IconButton, Textarea, toast } from '../../ui'
import { Prose } from '../../ui/Prose'
import type { ChatMessage } from '../../services/chatApi'
import type { TurnContext } from './useChatController'
import s from './coach.module.css'
import { TurnProcess } from './TurnProcess'
import { MemoryChips } from './MemoryChips'
import { QuestionSetCard, readQuestionSets } from './QuestionSetCard'
import { ActionDraftCards } from './ActionDraftCards'
import { PracticeFeedback, type CoachPracticeFeedback } from './PracticeFeedback'
import type { MemoryEvent, ChatActionDraft } from '../../services/chatApi'

function imageSrc(img: string) {
  return img.startsWith('data:') ? img : `data:image/png;base64,${img}`
}

export const UserTurn = memo(function UserTurn({
  message,
  onEdit,
  disabled,
}: {
  message: ChatMessage
  onEdit?: (next: string) => void
  disabled?: boolean
}) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(message.content)
  const submit = () => {
    const next = draft.trim()
    setEditing(false)
    if (next && next !== message.content) onEdit?.(next)
  }
  if (editing) {
    return (
      <div className={s.turnUser}>
        <div className={s.editBox}>
          <Textarea
            autoGrow
            autoFocus
            value={draft}
            onChange={e => setDraft(e.target.value)}
            aria-label="编辑消息"
            onKeyDown={e => {
              if (e.key === 'Escape') {
                e.preventDefault()
                setDraft(message.content)
                setEditing(false)
              }
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submit()
            }}
          />
          <div className={s.editActions}>
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
              取消
            </Button>
            <Button size="sm" variant="primary" onClick={submit}>
              从这里重新提问
            </Button>
          </div>
        </div>
      </div>
    )
  }
  return (
    <div className={s.turnUser}>
      <div className={s.userCard}>
        {message.image_data && message.image_data.length > 0 && (
          <div className={s.userImages}>
            {message.image_data.map((img, i) => (
              <img key={i} src={imageSrc(img)} alt={`附图 ${i + 1}`} />
            ))}
          </div>
        )}
        {message.content}
        {onEdit && !disabled && (
          <span className={s.userTools}>
            <IconButton
              label="编辑并从这里重新提问"
              size="sm"
              onClick={() => {
                setDraft(message.content)
                setEditing(true)
              }}
            >
              <Pencil />
            </IconButton>
          </span>
        )}
      </div>
    </div>
  )
})

export const CoachTurn = memo(function CoachTurn({
  content,
  streaming,
  status,
  runId,
  conversationId,
  last,
  context,
  memoryEvents,
  practiceFeedback,
  drafts,
  failure,
  onRegenerate,
  onBranch,
  onQuote,
  onSideAsk,
  onOpenMaterial,
  onImportRoadmap,
  onOpenRoadmapDraft,
  onConnectAI,
  onResumed,
  questionSets,
}: {
  content: string
  streaming?: boolean
  status?: ChatMessage['status']
  failure?: string
  runId?: string
  conversationId?: number | null
  last?: boolean
  context?: TurnContext
  memoryEvents?: MemoryEvent[]
  practiceFeedback?: CoachPracticeFeedback[]
  drafts?: ChatActionDraft[]
  onRegenerate?: () => void
  onBranch?: () => void
  onQuote?: () => void
  onSideAsk?: (term: string, sourceExcerpt: string) => void
  onOpenMaterial?: (materialId: number, page?: number) => void
  onImportRoadmap?: () => void
  onOpenRoadmapDraft?: (path: string) => void
  onConnectAI?: () => void
  onResumed?: () => void | Promise<void>
  questionSets?: { userId: number; messageId: number; blocks: unknown; onAppend: (text: string, source: string) => boolean }
}) {
  const [copied, setCopied] = useState(false)
  const [pickedTerm, setPickedTerm] = useState('')
  const proseWrapRef = useRef<HTMLDivElement | null>(null)

  const handleProseMouseUp = () => {
    if (!onSideAsk || streaming || !proseWrapRef.current) return
    const sel = window.getSelection()
    if (!sel || sel.isCollapsed) return
    if (!sel.anchorNode || !proseWrapRef.current.contains(sel.anchorNode)) return
    const picked = sel.toString().replace(/\s+/g, ' ').trim()
    if (picked.length >= 2 && picked.length <= 80) {
      setPickedTerm(picked)
    }
  }
  const draftPreviewPath = content.match(/\/roadmap\?goal_id=\d+&draft=\d+/)?.[0] ?? null
  const needsAI = status === 'needs_ai'
  const blocks = !streaming && questionSets && conversationId ? readQuestionSets(questionSets.blocks) : []
  const incomplete = !streaming && !needsAI && (status === 'interrupted' || status === 'streaming')
  return (
    <div className={s.turnCoach} data-last={last || undefined}>
      <span className={s.seal} aria-hidden>
        <BrandMark size={15} />
      </span>
      <div className={s.coachBody}>
        <Badge>AI</Badge>
        {needsAI ? (
          <div role="alert" style={{ display: 'grid', gap: 8, padding: 12 }}>
            <strong>需要先连接 AI</strong>
            <p>教练需要你自己的 API Key。连接后可以重新发送这条问题。</p>
            <div><Button size="sm" onClick={onConnectAI}>粘贴 Key 连接</Button></div>
          </div>
        ) : blocks.length > 0 && questionSets && conversationId ? (
          blocks.map(block => (
            <QuestionSetCard key={`${questionSets.userId}:${conversationId}:${questionSets.messageId}:${block.block_id}`}
              block={block} userId={questionSets.userId} conversationId={conversationId}
              messageId={questionSets.messageId} onAppend={questionSets.onAppend} />
          ))
        ) : content ? (
          <div ref={proseWrapRef} onMouseUp={handleProseMouseUp}>
            <Prose streaming={streaming}>{content}</Prose>
            {pickedTerm && onSideAsk && !streaming && (
              <div className={s.sidePickBar} role="region" aria-label={tr('划词临时追问')}>
                <span className={s.sidePickText}>{pickedTerm}</span>
                <button
                  type="button"
                  className={s.sidePickBtn}
                  onClick={() => {
                    onSideAsk(pickedTerm, content.slice(0, 900))
                    setPickedTerm('')
                  }}
                >
                  <MessageCircleQuestion size={13} aria-hidden />
                  <span>{tr('临时小窗追问')}</span>
                </button>
                <button
                  type="button"
                  className={s.sidePickDismiss}
                  aria-label={tr('取消划词')}
                  onClick={() => setPickedTerm('')}
                >
                  <X size={12} aria-hidden />
                </button>
              </div>
            )}
          </div>
        ) : incomplete ? <p>这次回复未能生成正文。</p> : (
          <span className={s.thinking} role="status">
            <span className={s.thinkingDots} aria-hidden>
              <i />
              <i />
              <i />
            </span>
            正在查阅你的学习记录…
          </span>
        )}
        {incomplete && failure && (
          <div className={s.failure}>
            <p role="alert">{failure}</p>
            <div className={s.failureActions}>
              <Button size="sm" variant="soft" onClick={() => useShell.getState().openSettings('ai')}>{tr('检查模型设置')}</Button>
              {onRegenerate && <Button size="sm" variant="ghost" onClick={onRegenerate}>{tr('重新尝试')}</Button>}
            </div>
          </div>
        )}
        {incomplete && (!failure || content) && <p className={s.incomplete} role="status">未完成的回复 · 已保留收到的内容，可以重新生成。</p>}
        {context && <TurnProcess steps={context.process || []} stopReason={context.stopReason}
          active={!!streaming} execution={context.execution} status={status}
          runId={runId} conversationId={conversationId} onResumed={onResumed} />}
        {context && !streaming && <Consulted context={context} content={content} onOpenMaterial={onOpenMaterial} />}
        {!streaming && !!practiceFeedback?.length && <PracticeFeedback records={practiceFeedback} />}
        {!streaming && !!memoryEvents?.length && <MemoryChips events={memoryEvents} />}
        {!!(drafts?.length || context?.drafts?.length) && <ActionDraftCards drafts={drafts?.length ? drafts : context!.drafts} />}
        {!streaming && (content || incomplete) && (
          <div className={s.coachTools}>
            <IconButton
              label={copied ? '已复制' : '复制'}
              size="sm"
              onClick={() => {
                void navigator.clipboard?.writeText(content).then(() => {
                  setCopied(true)
                  window.setTimeout(() => setCopied(false), 1400)
                })
              }}
            >
              {copied ? <Check /> : <Copy />}
            </IconButton>
            {onQuote && (
              <IconButton label="摘录到笔记" size="sm" onClick={onQuote}>
                <NotebookPen />
              </IconButton>
            )}
            {onSideAsk && (
              <IconButton
                label="开临时小窗追问概念"
                size="sm"
                onClick={() => {
                  const firstLine = content.split(/\r?\n/).map(l => l.replace(/^[#*\-\s>`]+/, '').trim()).find(Boolean) || '概念追问'
                  onSideAsk(firstLine.slice(0, 40), content.slice(0, 900))
                }}
              >
                <MessageCircleQuestion />
              </IconButton>
            )}
            {onImportRoadmap && /(?:["']stages["']\s*:|^#{1,2}\s*(?:阶段|S\d|Stage))/im.test(content) && (
              <IconButton label="导入路线画布" size="sm" onClick={onImportRoadmap}>
                <FileInput />
              </IconButton>
            )}
            {draftPreviewPath && onOpenRoadmapDraft && (
              <Button variant="secondary" size="sm"
                onClick={() => onOpenRoadmapDraft(draftPreviewPath)}>
                <FileInput size={15}/> 检查 AI 修改的路线草案
              </Button>
            )}
            {onRegenerate && !failure && (
              <IconButton label="重新生成" size="sm" onClick={onRegenerate}>
                <RefreshCw />
              </IconButton>
            )}
            {onBranch && (
              <IconButton label="从这里创建分支" size="sm" onClick={onBranch}>
                <GitBranch />
              </IconButton>
            )}
          </div>
        )}
      </div>
    </div>
  )
})

function extractCitedPages(content: string): number[] {
  const pages: number[] = []
  const seen = new Set<number>()
  for (const m of content.matchAll(/(?:\[P\.(\d{1,5})\]|第\s*(\d{1,5})\s*页)/gi)) {
    const num = Number(m[1] || m[2])
    if (Number.isInteger(num) && num >= 1 && num <= 20000 && !seen.has(num)) {
      seen.add(num)
      pages.push(num)
      if (pages.length >= 5) break
    }
  }
  return pages
}

function Consulted({
  context,
  content,
  onOpenMaterial,
}: {
  context: TurnContext
  content?: string
  onOpenMaterial?: (materialId: number, page?: number) => void
}) {
  const navigate = useNavigate()
  const total = context.memories.length + context.notes.length + context.web.length + context.materials.length
  if (total === 0 && !context.notice) return null
  const replyPages = content ? extractCitedPages(content) : []
  return (
    <div className={s.consulted}>
      <span className={s.consultedLabel}>参考了</span>
      {context.materials.map(m => {
        const mergedPages = Array.from(new Set([...(m.pages ?? []), ...(context.materials.length === 1 ? replyPages : [])])).slice(0, 5)
        return (
          <span key={`m${m.id}`} className={s.srcGroup}>
            <button
              type="button"
              className={s.srcChip}
              onClick={() => (onOpenMaterial ? onOpenMaterial(m.id, mergedPages[0]) : navigate(`/materials?id=${m.id}`))}
              title={m.title}
            >
              <Library aria-hidden />
              <span>{m.title}</span>
            </button>
            {mergedPages.map(page => (
              <button
                key={`m${m.id}-p${page}`}
                type="button"
                className={s.pageChip}
                title={tr('打开右侧精读定位到该页')}
                onClick={() => (onOpenMaterial ? onOpenMaterial(m.id, page) : navigate(`/?material_id=${m.id}&reader=1`))}
              >
                P.{page}
              </button>
            ))}
          </span>
        )
      })}
      {context.notes.slice(0, 4).map(n => (
        <button key={`n${n.id}`} type="button" className={s.srcChip} onClick={() => navigate('/notes')} title={n.excerpt}>
          <FileText aria-hidden />
          <span>{n.title}</span>
        </button>
      ))}
      {context.memories.slice(0, 3).map(m => (
        <button key={`r${m.id}`} type="button" className={s.srcChip} data-kind="memory" onClick={() => navigate('/memory')} title={m.value}>
          <Brain aria-hidden />
          <span>{m.value}</span>
        </button>
      ))}
      {context.web.slice(0, 4).map(w => (
        <a key={w.url} className={s.srcChip} href={w.url} target="_blank" rel="noreferrer noopener" title={w.snippet || w.title}>
          <Globe aria-hidden />
          <span>{w.source_domain || w.title}</span>
        </a>
      ))}
      {context.notice && <span>{context.notice}</span>}
    </div>
  )
}

export function StreamError({ message, onDismiss }: { message: string; onDismiss: () => void }) {
  return (
    <div className={s.turnCoach}>
      <span className={s.seal} aria-hidden>
        <X />
      </span>
      <div className={s.coachBody} role="alert">
        <p style={{ margin: 0, color: 'var(--mx-danger)' }}>{message}</p>
        <Button size="sm" variant="ghost" onClick={onDismiss} style={{ marginTop: 8 }}>
          知道了
        </Button>
      </div>
    </div>
  )
}

export function copyToast() {
  toast.success('已复制')
}
