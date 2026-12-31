import { useState, type CSSProperties, type ReactNode } from 'react'
import { Bookmark, Highlighter, Pencil, Quote, Sparkles, StickyNote, Trash2, X } from 'lucide-react'
import type { MaterialHighlight } from '../../services/highlightApi'
import { quoteCardUrl, type MaterialInsight } from '../../services/insightApi'
import type { MaterialAnnotation, MaterialBookmark } from '../../services/readerStateApi'
import s from './ReaderMarksPanel.module.css'

export type MarksTab = 'bookmarks' | 'highlights' | 'annotations' | 'insights'

interface ReaderMarksPanelProps {
  open: boolean
  bookmarks: MaterialBookmark[]
  highlights: MaterialHighlight[]
  annotations: MaterialAnnotation[]
  onClose: () => void
  /** 跳转目标：纯字符偏移，或带 locator（EPUB spine / PDF 页码） */
  onJump: (target: { offset: number; locator?: string | null }) => void
  onDeleteBookmark: (bookmarkId: number) => void | Promise<void>
  onDeleteHighlight: (highlightId: number) => void | Promise<void>
  onDeleteAnnotation: (annotationId: number) => void | Promise<void>
  onUpdateAnnotation: (annotationId: number, body: string) => void | Promise<void>
  /** 问答洞见（可选）：给了才显示「洞见」页签，课时页不传即不出现。 */
  insights?: MaterialInsight[]
  onDeleteInsight?: (insightId: number) => void | Promise<void>
  /** 点洞见里的页码，跳到 PDF 对应页。 */
  onJumpPage?: (page: number) => void
  initialTab?: MarksTab
}

/** Highlight colours come from the highlighter palette; keep them readable in both themes. */
const COLORS: Record<string, string> = {
  amber: 'var(--mx-evidence-mark, rgba(224, 175, 76, 0.55))',
  yellow: 'rgba(233, 196, 84, 0.62)',
  green: 'rgba(120, 186, 128, 0.48)',
  blue: 'rgba(112, 160, 214, 0.46)',
  pink: 'rgba(216, 132, 158, 0.46)',
  purple: 'rgba(160, 138, 208, 0.46)',
}

function percentLabel(percent: number): string {
  const value = Number.isFinite(percent) ? percent : 0
  return `约 ${Math.round(Math.min(100, Math.max(0, value)))}%`
}

function bookmarkTitle(bookmark: MaterialBookmark): string {
  const label = bookmark.label?.trim()
  return label ? label : percentLabel(bookmark.percent)
}

export function ReaderMarksPanel({
  open,
  bookmarks,
  highlights,
  annotations,
  onClose,
  onJump,
  onDeleteBookmark,
  onDeleteHighlight,
  onDeleteAnnotation,
  onUpdateAnnotation,
  insights,
  onDeleteInsight,
  onJumpPage,
  initialTab = 'bookmarks',
}: ReaderMarksPanelProps) {
  const [tab, setTab] = useState<MarksTab>(initialTab)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)

  if (!open) return null

  const startEdit = (annotation: MaterialAnnotation) => {
    setEditingId(annotation.id)
    setDraft(annotation.body)
  }

  const cancelEdit = () => {
    setEditingId(null)
    setDraft('')
  }

  const commitEdit = async (annotationId: number) => {
    const body = draft.trim()
    if (!body || saving) return
    setSaving(true)
    try {
      await onUpdateAnnotation(annotationId, body)
      setEditingId(null)
      setDraft('')
    } finally {
      setSaving(false)
    }
  }

  const tabs: Array<{ key: MarksTab; label: string; count: number; icon: ReactNode }> = [
    { key: 'bookmarks', label: '书签', count: bookmarks.length, icon: <Bookmark aria-hidden="true" /> },
    { key: 'highlights', label: '高亮', count: highlights.length, icon: <Highlighter aria-hidden="true" /> },
    { key: 'annotations', label: '批注', count: annotations.length, icon: <StickyNote aria-hidden="true" /> },
  ]
  if (insights) {
    tabs.push({ key: 'insights', label: '洞见', count: insights.length, icon: <Sparkles aria-hidden="true" /> })
  }

  return (
    <div className={s.sheet}>
      <button type="button" className={s.backdrop} aria-label="关闭标记抽屉" onClick={onClose} />
      <div className={s.panel} role="dialog" aria-label="书签、高亮与批注">
        <header className={s.head}>
          <p className={s.title}>标记</p>
          <button type="button" className={s.iconBtn} aria-label="关闭标记" onClick={onClose}>
            <X aria-hidden="true" />
          </button>
        </header>

        <div className={s.tabs} role="tablist" aria-label="标记分类">
          {tabs.map(item => (
            <button
              key={item.key}
              type="button"
              role="tab"
              className={s.tab}
              data-active={tab === item.key || undefined}
              aria-selected={tab === item.key}
              aria-controls={`marks-panel-${item.key}`}
              onClick={() => {
                setTab(item.key)
                cancelEdit()
              }}
            >
              <span className={s.tabIcon}>{item.icon}</span>
              {item.label}
              <span className={s.tabCount}>{item.count}</span>
            </button>
          ))}
        </div>

        <div className={s.body} role="tabpanel" id={`marks-panel-${tab}`}>
          {tab === 'bookmarks' && (
            bookmarks.length === 0 ? (
              <p className={s.empty}>还没有书签，点工具栏书签按钮收藏当前位置</p>
            ) : (
              <ul className={s.list}>
                {bookmarks.map(bookmark => (
                  <li key={bookmark.id} className={s.item}>
                    <button type="button" className={s.row} onClick={() => onJump({ offset: bookmark.offset, locator: bookmark.locator })}>
                      <span className={s.rowMain}>
                        <span className={s.rowTitle}>{bookmarkTitle(bookmark)}</span>
                        <span className={s.rowMeta}>
                          {bookmark.chapter_title ? `${bookmark.chapter_title} · ` : ''}
                          {percentLabel(bookmark.percent)}
                        </span>
                      </span>
                    </button>
                    <button
                      type="button"
                      className={s.delete}
                      aria-label="删除书签"
                      onClick={() => void onDeleteBookmark(bookmark.id)}
                    >
                      <Trash2 aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            )
          )}

          {tab === 'highlights' && (
            highlights.length === 0 ? (
              <p className={s.empty}>选中正文就能高亮</p>
            ) : (
              <ul className={s.list}>
                {highlights.map(highlight => (
                  <li key={highlight.id} className={s.item}>
                    <button type="button" className={s.row} onClick={() => onJump({ offset: highlight.start_offset, locator: highlight.locator })}>
                      <span className={s.rowMain}>
                        <span className={s.rowTitle} data-clamp="one">{highlight.quote}</span>
                        <span className={s.rowMeta}>
                          <i
                            className={s.dot}
                            aria-hidden="true"
                            style={{ '--dot-fill': COLORS[highlight.color] ?? COLORS.amber } as CSSProperties}
                          />
                          {highlight.color}
                        </span>
                      </span>
                    </button>
                    <a
                      className={s.iconBtn}
                      href={quoteCardUrl(highlight.id, highlight.color)}
                      target="_blank"
                      rel="noreferrer"
                      download={`quote-${highlight.id}.png`}
                      aria-label="生成金句卡"
                      title="生成金句卡"
                    >
                      <Quote aria-hidden="true" />
                    </a>
                    <button
                      type="button"
                      className={s.delete}
                      aria-label="删除高亮"
                      onClick={() => void onDeleteHighlight(highlight.id)}
                    >
                      <Trash2 aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            )
          )}

          {tab === 'annotations' && (
            annotations.length === 0 ? (
              <p className={s.empty}>选中正文 → 批注，写下你的想法</p>
            ) : (
              <ul className={s.list}>
                {annotations.map(annotation => (
                  <li key={annotation.id} className={s.item} data-editing={editingId === annotation.id || undefined}>
                    {editingId === annotation.id ? (
                      <div className={s.editor}>
                        <textarea
                          className={s.textarea}
                          value={draft}
                          aria-label="批注内容"
                          rows={3}
                          onChange={event => setDraft(event.target.value)}
                        />
                        <div className={s.editorActions}>
                          <button
                            type="button"
                            className={s.primary}
                            disabled={!draft.trim() || saving}
                            aria-label="保存批注"
                            onClick={() => void commitEdit(annotation.id)}
                          >
                            保存
                          </button>
                          <button type="button" className={s.ghost} aria-label="取消编辑" onClick={cancelEdit}>
                            取消
                          </button>
                        </div>
                      </div>
                    ) : (
                      <>
                        <button type="button" className={s.row} onClick={() => onJump({ offset: annotation.start_offset, locator: annotation.locator })}>
                          <span className={s.rowMain}>
                            <span className={s.rowTitle} data-clamp="two">{annotation.body}</span>
                            <span className={s.rowQuote} data-clamp="one">{annotation.quote}</span>
                            {annotation.chapter_title && (
                              <span className={s.rowContext} data-testid="annotation-context">
                                {annotation.chapter_title}
                              </span>
                            )}
                          </span>
                        </button>
                        <span className={s.rowActions}>
                          <button
                            type="button"
                            className={s.iconBtn}
                            aria-label="编辑批注"
                            onClick={() => startEdit(annotation)}
                          >
                            <Pencil aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            className={s.delete}
                            aria-label="删除批注"
                            onClick={() => void onDeleteAnnotation(annotation.id)}
                          >
                            <Trash2 aria-hidden="true" />
                          </button>
                        </span>
                      </>
                    )}
                  </li>
                ))}
              </ul>
            )
          )}

          {tab === 'insights' && insights && (
            insights.length === 0 ? (
              <p className={s.empty}>问过的问题里值得留下的结论，会自动出现在这里</p>
            ) : (
              <ul className={s.list}>
                {insights.map(insight => (
                  <li key={insight.id} className={s.item}>
                    <div className={s.row}>
                      <span className={s.rowMain}>
                        {insight.question && (
                          <span className={s.rowQuote} data-clamp="two">{insight.question}</span>
                        )}
                        <span className={s.rowTitle} data-clamp="three">{insight.answer}</span>
                        {insight.pages.length > 0 && onJumpPage && (
                          <span className={s.pageChips}>
                            {insight.pages.map(pageNo => (
                              <button
                                key={pageNo}
                                type="button"
                                className={s.pageChip}
                                onClick={() => onJumpPage(pageNo)}
                              >
                                第 {pageNo} 页
                              </button>
                            ))}
                          </span>
                        )}
                      </span>
                    </div>
                    {onDeleteInsight && (
                      <button
                        type="button"
                        className={s.delete}
                        aria-label="删除洞见"
                        onClick={() => void onDeleteInsight(insight.id)}
                      >
                        <Trash2 aria-hidden="true" />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )
          )}
        </div>
      </div>
    </div>
  )
}
