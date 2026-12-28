import { useContext, useEffect, useState } from 'react'
import * as RPopover from '@radix-ui/react-popover'
import { QueryClientContext } from '@tanstack/react-query'
import { Check, Flag, Loader2, X } from 'lucide-react'
import { tr } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  reportQuestionDispute,
  resolveQuestionDispute,
  type QuestionDisputeResponse,
  type QuestionDisputeState,
} from '../../services/questionDistillationApi'
import { toast } from '../../ui/toast'
import s from './questionDisputePopover.module.css'

const REASON_OPTIONS: ReadonlyArray<{ code: string; label: string }> = [
  { code: 'wrong_answer', label: '答案有误' },
  { code: 'missing_text', label: '题干漏字' },
  { code: 'garbled_formula', label: '公式乱码' },
  { code: 'imprecise_explanation', label: '解析不严谨' },
]

export interface QuestionDisputePopoverProps {
  sourceId: number
  disputeState?: QuestionDisputeState | null
  disputeNote?: string | null
  compact?: boolean
  align?: 'start' | 'center' | 'end'
  side?: 'top' | 'right' | 'bottom' | 'left'
  onUpdated?: (response: QuestionDisputeResponse) => void
  className?: string
}

export function QuestionDisputePopover({
  sourceId,
  disputeState,
  disputeNote,
  compact = false,
  align = 'end',
  side = 'bottom',
  onUpdated,
  className,
}: QuestionDisputePopoverProps) {
  const qc = useContext(QueryClientContext)
  const [open, setOpen] = useState(false)
  const [localState, setLocalState] = useState<QuestionDisputeState>(disputeState ?? 'none')
  const [localNote, setLocalNote] = useState<string>(disputeNote ?? '')
  const [reasonCode, setReasonCode] = useState<string>('wrong_answer')
  const [note, setNote] = useState('')
  const [correctedAnswer, setCorrectedAnswer] = useState('')
  const [showCorrectionInput, setShowCorrectionInput] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setLocalState(disputeState ?? 'none')
  }, [disputeState, sourceId])

  useEffect(() => {
    setLocalNote(disputeNote ?? '')
  }, [disputeNote, sourceId])

  const isDisputed = localState === 'disputed'

  const resetForm = () => {
    setNote('')
    setCorrectedAnswer('')
    setShowCorrectionInput(false)
    setError(null)
  }

  const handleOpenChange = (next: boolean) => {
    if (busy) return
    setOpen(next)
    if (!next) resetForm()
  }

  const syncAfterMutation = (res: QuestionDisputeResponse) => {
    setLocalState(res.dispute_state)
    setLocalNote(res.dispute_note ?? '')
    onUpdated?.(res)
    if (qc) {
      void qc.invalidateQueries({ queryKey: ['question-distillation'] })
    }
  }

  const handleReport = async () => {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const cleanAnswer = correctedAnswer.trim()
      const res = await reportQuestionDispute(sourceId, {
        reason_code: reasonCode,
        note: note.trim(),
        corrected_answer: cleanAnswer || null,
      })
      syncAfterMutation(res)
      setOpen(false)
      resetForm()
      toast.info(cleanAnswer ? tr('已更新修正答案') : tr('已标记争议，系统将暂停出题'))
    } catch (err) {
      setError(getApiErrorMessage(err, tr('提交纠错失败，请稍后重试')))
    } finally {
      setBusy(false)
    }
  }

  const handleResolve = async (action: 'confirm_valid' | 'apply_correction') => {
    if (busy) return
    const cleanAnswer = correctedAnswer.trim()
    if (action === 'apply_correction' && !cleanAnswer) {
      setError(tr('请先输入修正答案'))
      return
    }
    setBusy(true)
    setError(null)
    try {
      const res = await resolveQuestionDispute(sourceId, {
        action,
        corrected_answer: action === 'apply_correction' ? cleanAnswer : null,
        note: note.trim(),
      })
      syncAfterMutation(res)
      setOpen(false)
      resetForm()
      toast.info(action === 'confirm_valid' ? tr('已恢复为正常题目') : tr('已应用修正答案'))
    } catch (err) {
      setError(getApiErrorMessage(err, tr('处理争议失败，请稍后重试')))
    } finally {
      setBusy(false)
    }
  }

  const wantCorrectionField = reasonCode === 'wrong_answer' || showCorrectionInput

  return (
    <RPopover.Root open={open} onOpenChange={handleOpenChange}>
      <RPopover.Trigger asChild>
        <button
          type="button"
          className={className ? `${s.trigger} ${className}` : s.trigger}
          data-disputed={isDisputed || undefined}
          data-compact={compact || undefined}
          aria-label={isDisputed ? tr('查看或解除题目争议') : tr('纠错')}
          title={isDisputed ? tr('已标记争议，点击恢复正常或应用修正') : tr('反馈题目或答案问题')}
        >
          <Flag size={12} strokeWidth={1.5} aria-hidden />
          <span>{isDisputed ? tr('已标记争议') : tr('纠错')}</span>
        </button>
      </RPopover.Trigger>
      <RPopover.Portal>
        <RPopover.Content
          side={side}
          align={align}
          sideOffset={6}
          collisionPadding={8}
          className={s.popover}
          role="dialog"
          aria-label={tr('题目纠错')}
        >
          <div className={s.head}>
            <span className={s.title}>
              {isDisputed && <span className={s.statusDot} aria-hidden />}
              <span>{isDisputed ? tr('题目争议处理') : tr('反馈题目问题')}</span>
            </span>
            <button
              type="button"
              className={s.closeBtn}
              aria-label={tr('关闭')}
              onClick={() => handleOpenChange(false)}
            >
              <X size={13} strokeWidth={1.6} aria-hidden />
            </button>
          </div>

          {!isDisputed ? (
            <>
              <div className={s.reasonGrid} role="group" aria-label={tr('问题类型')}>
                {REASON_OPTIONS.map(option => (
                  <button
                    key={option.code}
                    type="button"
                    className={s.reasonPill}
                    aria-pressed={reasonCode === option.code}
                    disabled={busy}
                    onClick={() => setReasonCode(option.code)}
                  >
                    {tr(option.label)}
                  </button>
                ))}
              </div>

              <input
                type="text"
                className={s.input}
                value={note}
                disabled={busy}
                maxLength={500}
                placeholder={tr('补充说明（选填）')}
                aria-label={tr('补充说明')}
                onChange={event => setNote(event.target.value)}
              />

              {wantCorrectionField ? (
                <input
                  type="text"
                  className={s.input}
                  value={correctedAnswer}
                  disabled={busy}
                  maxLength={1000}
                  placeholder={tr('修正后的答案（选填）')}
                  aria-label={tr('修正答案')}
                  onChange={event => setCorrectedAnswer(event.target.value)}
                />
              ) : (
                <button
                  type="button"
                  className={s.linkToggle}
                  disabled={busy}
                  onClick={() => setShowCorrectionInput(true)}
                >
                  {tr('附带修正答案')}
                </button>
              )}

              {error && <p className={s.errorText} role="alert">{error}</p>}

              <div className={s.actions}>
                <button
                  type="button"
                  className={`${s.actionBtn} ${s.actionBtnPrimary}`}
                  disabled={busy}
                  onClick={() => void handleReport()}
                >
                  {busy ? <Loader2 size={12} aria-hidden /> : <Check size={12} strokeWidth={1.7} aria-hidden />}
                  <span>{tr('提交纠错')}</span>
                </button>
              </div>
            </>
          ) : (
            <>
              {localNote && <p className={s.disputeNote}>{localNote}</p>}

              <input
                type="text"
                className={s.input}
                value={correctedAnswer}
                disabled={busy}
                maxLength={1000}
                placeholder={tr('输入修正答案以直接更新')}
                aria-label={tr('修正答案')}
                onChange={event => {
                  setCorrectedAnswer(event.target.value)
                  if (error) setError(null)
                }}
              />

              <input
                type="text"
                className={s.input}
                value={note}
                disabled={busy}
                maxLength={500}
                placeholder={tr('处理备注（选填）')}
                aria-label={tr('处理备注')}
                onChange={event => setNote(event.target.value)}
              />

              {error && <p className={s.errorText} role="alert">{error}</p>}

              <div className={s.actions}>
                <button
                  type="button"
                  className={s.actionBtn}
                  disabled={busy}
                  onClick={() => void handleResolve('confirm_valid')}
                >
                  {tr('恢复正常')}
                </button>
                <button
                  type="button"
                  className={`${s.actionBtn} ${s.actionBtnPrimary}`}
                  disabled={busy || !correctedAnswer.trim()}
                  onClick={() => void handleResolve('apply_correction')}
                >
                  {tr('应用修正')}
                </button>
              </div>
            </>
          )}
        </RPopover.Content>
      </RPopover.Portal>
    </RPopover.Root>
  )
}
