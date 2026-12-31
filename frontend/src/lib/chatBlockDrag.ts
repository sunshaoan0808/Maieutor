import { useRef, type HTMLAttributes } from 'react'
import { tr } from '../i18n'

export const CHAT_BLOCK_DRAG_MIME = 'application/x-maieutor-block'
export const COACH_NOTE_INSERT_EVENT = 'mx:coach-note-insert'

export type ChatDraggableBlockKind =
  | 'mindmap'
  | 'mermaid'
  | 'html'
  | 'figure-explain'
  | 'table'
  | 'callout'
  | 'image'
  | 'question-set'
  | 'code'
  | 'message'

export interface ChatDraggableBlock {
  kind: ChatDraggableBlockKind
  markdown: string
  title?: string
  label?: string
}

export const CHAT_BLOCK_LABELS: Record<ChatDraggableBlockKind, string> = {
  mindmap: '思维导图',
  mermaid: '流程图',
  html: '可视化卡片',
  'figure-explain': '图片拆解',
  table: '表格',
  callout: '重点卡片',
  image: '图片',
  'question-set': '自测题卡',
  code: '代码块',
  message: '对话',
}

export function blockDisplayLabel(block: Pick<ChatDraggableBlock, 'kind' | 'label'>): string {
  return block.label || tr(CHAT_BLOCK_LABELS[block.kind] ?? '内容块')
}

let activeDraggingContainer: HTMLElement | null = null

function attachDragGhost(dt: DataTransfer, payload: ChatDraggableBlock): void {
  if (typeof document === 'undefined' || typeof dt.setDragImage !== 'function') return
  const ghost = document.createElement('div')
  ghost.style.position = 'fixed'
  ghost.style.top = '-9999px'
  ghost.style.left = '-9999px'
  ghost.style.zIndex = '9999'
  ghost.style.display = 'inline-flex'
  ghost.style.alignItems = 'center'
  ghost.style.gap = '8px'
  ghost.style.maxWidth = '280px'
  ghost.style.padding = '8px 13px'
  ghost.style.borderRadius = '12px'
  ghost.style.background = 'var(--mx-raised, #fffdf9)'
  ghost.style.color = 'var(--mx-text, #171614)'
  ghost.style.border = '1px solid var(--mx-border-strong, rgba(23,22,20,0.16))'
  ghost.style.boxShadow = '0 12px 28px -8px rgba(23, 22, 20, 0.26)'
  ghost.style.fontFamily = 'var(--mx-font-sans, -apple-system, sans-serif)'
  ghost.style.fontSize = '12.5px'
  ghost.style.fontWeight = '600'
  ghost.style.whiteSpace = 'nowrap'
  ghost.style.overflow = 'hidden'
  ghost.style.textOverflow = 'ellipsis'
  ghost.style.pointerEvents = 'none'

  const tag = document.createElement('span')
  tag.textContent = blockDisplayLabel(payload)
  tag.style.padding = '1px 7px'
  tag.style.borderRadius = '999px'
  tag.style.background = 'var(--mx-evidence-soft, rgba(180, 106, 30, 0.14))'
  tag.style.color = 'var(--mx-evidence, #9a5a18)'
  tag.style.fontSize = '11px'
  tag.style.fontWeight = '620'
  ghost.appendChild(tag)

  const title = document.createElement('span')
  title.textContent = payload.title ? payload.title.slice(0, 26) : tr('拖入分栏笔记')
  title.style.overflow = 'hidden'
  title.style.textOverflow = 'ellipsis'
  ghost.appendChild(title)

  document.body.appendChild(ghost)
  try {
    dt.setDragImage(ghost, 22, 18)
  } catch {
    /* ignore restricted environments */
  }
  const cleanup = () => ghost.remove()
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(cleanup)
  else setTimeout(cleanup, 0)
}

export function writeChatBlockDragData(dt: DataTransfer, block: ChatDraggableBlock, sourceEl?: HTMLElement | null): void {
  const payload: ChatDraggableBlock = {
    kind: block.kind,
    markdown: block.markdown.trim(),
    title: block.title?.trim() || undefined,
    label: blockDisplayLabel(block),
  }
  dt.effectAllowed = 'copy'
  try {
    dt.setData(CHAT_BLOCK_DRAG_MIME, JSON.stringify(payload))
  } catch {
    // Some restricted environments may disallow custom MIME types
  }
  dt.setData('text/plain', payload.markdown)
  attachDragGhost(dt, payload)
  if (typeof document !== 'undefined') {
    document.body.dataset.mxDraggingBlock = 'true'
    if (activeDraggingContainer) delete activeDraggingContainer.dataset.mxBlockDragging
    const host = sourceEl?.closest<HTMLElement>('[data-mx-drag-card]') ?? sourceEl?.parentElement ?? null
    if (host) {
      host.dataset.mxBlockDragging = 'true'
      activeDraggingContainer = host
    }
  }
}

export function clearChatBlockDragState(): void {
  if (typeof document !== 'undefined') {
    delete document.body.dataset.mxDraggingBlock
  }
  if (activeDraggingContainer) {
    delete activeDraggingContainer.dataset.mxBlockDragging
    activeDraggingContainer = null
  }
}

const INTERACTIVE = 'button, a, input, textarea, select, [role="button"], [contenteditable="true"]'

export function useBlockHeaderDrag(block: ChatDraggableBlock | null): HTMLAttributes<HTMLElement> {
  const fromControl = useRef(false)
  if (!block) return {}
  return {
    draggable: true,
    title: tr('按住标题栏拖到分栏笔记'),
    // Browsers retarget dragstart to the draggable ancestor, even for a press on a button.
    onPointerDownCapture: e => {
      const control = (e.target as Element).closest(INTERACTIVE)
      fromControl.current = !!control && e.currentTarget.contains(control)
    },
    onDragStart: e => {
      if (fromControl.current || e.target !== e.currentTarget) {
        e.preventDefault()
        return
      }
      writeChatBlockDragData(e.dataTransfer, block, e.currentTarget)
    },
    onDragEnd: clearChatBlockDragState,
  }
}

export function hasChatBlockDragData(dt: DataTransfer | null | undefined): boolean {
  if (!dt || !dt.types) return false
  return Array.from(dt.types).includes(CHAT_BLOCK_DRAG_MIME)
}

export function readChatBlockDragData(dt: DataTransfer | null | undefined): ChatDraggableBlock | null {
  if (!dt) return null
  try {
    const raw = dt.getData(CHAT_BLOCK_DRAG_MIME)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<ChatDraggableBlock>
    if (!parsed || typeof parsed.markdown !== 'string' || !parsed.markdown.trim()) return null
    const kind = (parsed.kind && parsed.kind in CHAT_BLOCK_LABELS ? parsed.kind : 'code') as ChatDraggableBlockKind
    return {
      kind,
      markdown: parsed.markdown.trim(),
      title: typeof parsed.title === 'string' && parsed.title.trim() ? parsed.title.trim() : undefined,
      label: typeof parsed.label === 'string' && parsed.label.trim() ? parsed.label.trim() : tr(CHAT_BLOCK_LABELS[kind]),
    }
  } catch {
    return null
  }
}

/** The shell owns one insert target across all pages. */
export function requestInsertBlockToNotes(block: ChatDraggableBlock): boolean {
  const markdown = block.markdown.trim()
  if (!markdown || typeof window === 'undefined') return false
  const payload: ChatDraggableBlock = {
    ...block,
    markdown,
    label: blockDisplayLabel(block),
  }
  const event = new CustomEvent<ChatDraggableBlock>(COACH_NOTE_INSERT_EVENT, {
    detail: payload,
    cancelable: true,
  })
  return !window.dispatchEvent(event)
}

export interface QuestionSetLike {
  title?: string
  intro?: string | null
  questions: Array<{
    prompt: string
    hint?: string | null
    options?: string[]
  }>
}

const LETTERS = ['A', 'B', 'C', 'D', 'E', 'F']

export function formatQuestionSetAsMarkdown(block: QuestionSetLike): string {
  const lines: string[] = []
  const heading = (block.title || '自测题卡').trim()
  lines.push(`> [!NOTE] ${heading}`)
  if (block.intro?.trim()) {
    lines.push(`> ${block.intro.trim()}`)
  }
  lines.push('')
  block.questions.forEach((q, idx) => {
    lines.push(`${idx + 1}. ${q.prompt.trim()}`)
    if (q.hint?.trim()) {
      lines.push(`   - 提示：${q.hint.trim()}`)
    }
    if (Array.isArray(q.options) && q.options.length > 0) {
      q.options.forEach((opt, oi) => {
        const prefix = LETTERS[oi] ? `${LETTERS[oi]}. ` : '- '
        lines.push(`   - ${prefix}${opt.trim()}`)
      })
    }
  })
  return lines.join('\n').trim()
}
