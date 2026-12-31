import { useId, useState } from 'react'
import { ChevronDown, Compass, Sparkles } from 'lucide-react'
import { tr, trf } from '../../i18n'
import {
  submitP1BehaviorFeedback,
  type P1BehaviorFeedbackPayload,
  type P1ProactiveSuggestion,
} from '../../services/questionDistillationApi'
import s from './p1BehaviorSuggestionCard.module.css'

export interface P1BehaviorSuggestionCardProps {
  suggestion?: P1ProactiveSuggestion | null
  onTryOne?: (suggestion: P1ProactiveSuggestion) => void
  onFeedback?: (payload: P1BehaviorFeedbackPayload) => Promise<unknown> | void
  className?: string
}

export function P1BehaviorSuggestionCard({
  suggestion,
  onTryOne,
  onFeedback,
  className,
}: P1BehaviorSuggestionCardProps) {
  const [basisOpen, setBasisOpen] = useState(false)
  const [excludedIds, setExcludedIds] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [handledMessage, setHandledMessage] = useState<string | null>(null)
  const evidenceId = useId()

  if (!suggestion || !suggestion.eligible) return null

  if (handledMessage) {
    return (
      <div className={s.statusNote} role="status" data-p1-behavior-suggestion="handled">
        {handledMessage}
      </div>
    )
  }

  const quotes = (suggestion.evidence_quotes ?? []).filter(
    item => item && !excludedIds.includes(item.root_id),
  )

  const dispatchFeedback = async (payload: P1BehaviorFeedbackPayload) => {
    if (onFeedback) {
      await onFeedback(payload)
      return
    }
    await submitP1BehaviorFeedback(payload)
  }

  const handleAction = async (action: 'dismiss' | 'narrow_scope') => {
    if (busy) return
    setBusy(true)
    try {
      await dispatchFeedback({
        action,
        skill_key: suggestion.skill_key,
      })
      setHandledMessage(action === 'dismiss' ? tr('已收起这条建议') : tr('已记录反馈'))
    } catch {
      // Keep the card interactive on transient failures
    } finally {
      setBusy(false)
    }
  }

  const handleExcludeQuote = async (rootId: string) => {
    if (busy) return
    setBusy(true)
    try {
      await dispatchFeedback({
        action: 'exclude_evidence',
        skill_key: suggestion.skill_key,
        evidence_root_id: rootId,
      })
      setExcludedIds(prev => (prev.includes(rootId) ? prev : [...prev, rootId]))
    } catch {
      // Leave evidence row untouched on transient failures
    } finally {
      setBusy(false)
    }
  }

  const primaryLabel = suggestion.action_label?.trim() || tr('试 1 题')
  const evidenceCount = quotes.length || suggestion.evidence_count

  return (
    <section
      className={className ? `${s.card} ${className}` : s.card}
      role="region"
      aria-label={tr('学习节奏建议')}
      data-p1-behavior-suggestion="active"
    >
      <div className={s.head}>
        <span className={s.titleMeta}>
          <Compass size={14} strokeWidth={1.6} aria-hidden />
          <span>{tr('学习节奏建议')}</span>
        </span>
        {(quotes.length > 0 || suggestion.evidence_count > 0) && (
          <button
            type="button"
            className={s.basisToggle}
            aria-expanded={basisOpen}
            aria-controls={evidenceId}
            onClick={() => setBasisOpen(prev => !prev)}
          >
            <span>
              {evidenceCount > 0 ? trf('依据 ({0})', [evidenceCount]) : tr('依据')}
            </span>
            <ChevronDown
              size={12}
              strokeWidth={1.6}
              className={s.chevron}
              data-open={basisOpen || undefined}
              aria-hidden
            />
          </button>
        )}
      </div>

      <p className={s.headline}>{suggestion.headline}</p>

      <div className={s.actions}>
        <button
          type="button"
          className={s.primaryBtn}
          disabled={busy}
          onClick={() => onTryOne?.(suggestion)}
        >
          <Sparkles size={12} strokeWidth={1.6} aria-hidden />
          <span>{primaryLabel}</span>
        </button>
        <button
          type="button"
          className={s.ghostBtn}
          disabled={busy}
          onClick={() => void handleAction('dismiss')}
        >
          {tr('稍后')}
        </button>
        <button
          type="button"
          className={s.ghostBtn}
          disabled={busy}
          onClick={() => void handleAction('narrow_scope')}
        >
          {tr('不准确')}
        </button>
      </div>

      {basisOpen && (
        <div id={evidenceId} className={s.evidenceBox} data-evidence-disclosure="open">
          {quotes.length === 0 ? (
            <p className={s.evidenceEmpty}>{tr('暂无可展示的原始依据')}</p>
          ) : (
            <ul className={s.evidenceList}>
              {quotes.map(item => (
                <li key={item.root_id} className={s.evidenceItem}>
                  <p className={s.evidenceQuote}>{item.quote}</p>
                  <button
                    type="button"
                    className={s.excludeBtn}
                    disabled={busy}
                    onClick={() => void handleExcludeQuote(item.root_id)}
                  >
                    {tr('排除')}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  )
}
