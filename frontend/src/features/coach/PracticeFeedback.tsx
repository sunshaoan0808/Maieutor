import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { CircleCheck, CircleDot, CircleX, GitCompareArrows, Undo2 } from 'lucide-react'
import { apiFetch } from '../../services/apiClient'
import type { ChapterProgressSnapshot } from '../../services/learningApi'
import { planTargetedPractice } from '../../services/questionDistillationApi'
import { tr, trf, useLocaleStore } from '../../i18n'
import { ConceptDotsMini } from '../../ui/ConceptProgress'
import { Button, toast } from '../../ui'
import s from './practiceFeedback.module.css'

export interface PracticeCounterfactualOffer {
  eligible?: boolean
  material_id?: number | null
  chapter_id?: number | null
  question_source_id?: number | null
  target_goal?: string | null
  learner_wrong_answer?: string | null
  label?: string | null
}

export interface CoachPracticeFeedback {
  recorded: boolean
  event_id: number
  evidence_id?: number | null
  turn_id?: string
  verdict: 'correct' | 'partial' | 'wrong'
  concept_name?: string | null
  revoked?: boolean
  chapter_id?: number | null
  mastery_before?: number | null
  mastery_after?: number | null
  mastery_model_version?: string | null
  mastery_reason?: string | null
  progress_before?: ChapterProgressSnapshot | null
  progress_after?: ChapterProgressSnapshot | null
  assessment_source?: string
  counterfactual_offer?: PracticeCounterfactualOffer | null
}

const VERDICT = {
  correct: { icon: CircleCheck, zh: '正确', en: 'Correct' },
  partial: { icon: CircleDot, zh: '部分正确', en: 'Partly correct' },
  wrong: { icon: CircleX, zh: '不正确', en: 'Not quite' },
} as const

/** The verdict comes first. Undo remains visible and durable after refresh. */
export function PracticeFeedback({
  records,
  counterfactualOffer,
  onStartCounterfactual,
}: {
  records: CoachPracticeFeedback[]
  counterfactualOffer?: PracticeCounterfactualOffer | null
  onStartCounterfactual?: (record: CoachPracticeFeedback, offer: PracticeCounterfactualOffer) => void
}) {
  const en = useLocaleStore(state => state.locale) === 'en-US'
  const client = useQueryClient()
  const [undone, setUndone] = useState<Record<number, CoachPracticeFeedback>>({})
  const [busy, setBusy] = useState<number | null>(null)
  const [cfBusy, setCfBusy] = useState<number | null>(null)
  const [error, setError] = useState<number | null>(null)

  const startCounterfactual = async (
    record: CoachPracticeFeedback,
    offer: PracticeCounterfactualOffer,
  ) => {
    if (onStartCounterfactual) {
      onStartCounterfactual(record, offer)
      return
    }
    if (cfBusy !== null) return
    setCfBusy(record.event_id)
    try {
      await planTargetedPractice({
        material_id: offer.material_id ?? null,
        chapter_id: offer.chapter_id ?? record.chapter_id ?? null,
        target_goal: offer.target_goal ?? record.concept_name ?? undefined,
        count: 1,
        mode: 'practice',
        generate_counterfactual: true,
        learner_wrong_answer: offer.learner_wrong_answer ?? undefined,
      })
      toast.info(tr('已准备好 1 道对比题，可前往练习'))
    } catch {
      toast.error(tr('暂时无法生成对比题，请稍后重试'))
    } finally {
      setCfBusy(null)
    }
  }
  const undo = async (record: CoachPracticeFeedback) => {
    setBusy(record.event_id)
    setError(null)
    try {
      const path = record.evidence_id
        ? `evidence/${record.evidence_id}`
        : `practice-events/${record.event_id}`
      const result = await apiFetch<CoachPracticeFeedback>(`/api/learner-model/${path}`, { method: 'DELETE' })
      if (!result.revoked) throw new Error('Undo not confirmed')
      setUndone(old => ({ ...old, [record.event_id]: result }))
      await Promise.all([
        client.invalidateQueries({ queryKey: ['learner'] }),
        client.invalidateQueries({ queryKey: ['learning'] }),
        client.invalidateQueries({ queryKey: ['day-progress'] }),
        client.invalidateQueries({ queryKey: ['coach', 'practice-feedback'] }),
      ])
    } catch {
      setError(record.event_id)
    } finally {
      setBusy(null)
    }
  }
  return (
    <div className={s.list} aria-label={en ? 'Practice feedback' : '练习反馈'}>
      {records.map(record => {
        const undoResult = undone[record.event_id]
        const revoked = !!record.revoked || !!undoResult
        const verdict = VERDICT[record.verdict]
        const Icon = verdict.icon
        const shown = undoResult ?? record
        const hasDelta = !revoked && record.mastery_before != null && record.mastery_after != null &&
          !!record.mastery_model_version && !record.mastery_reason
        const before = shown.progress_before?.observed_concepts
        const after = shown.progress_after?.observed_concepts
        return (
          <div key={record.event_id} className={s.card} data-verdict={record.verdict} data-revoked={String(revoked)}>
            <div className={s.head}>
              <strong className={s.verdict} data-feedback="result"><Icon aria-hidden />{en ? verdict.en : verdict.zh}</strong>
              {record.concept_name && <span className={s.concept}>{record.concept_name}</span>}
              {!revoked && <Button data-feedback="next" size="sm" variant="ghost" icon={<Undo2 />}
                className={s.undo} loading={busy === record.event_id} disabled={busy !== null}
                onClick={() => void undo(record)}>
                {busy === record.event_id ? tr('正在撤销…') : (en ? 'Undo' : '撤销')}
              </Button>}
            </div>
            <div className={s.change} role="status" data-feedback="change">
              {shown.progress_after && <ConceptDotsMini before={shown.progress_before} after={shown.progress_after}
                playKey={(undoResult ? 'undo-' : 'practice-') + record.event_id} showCount={false} />}
              <span>{revoked
                ? tr('已撤销这次练习记录')
                : hasDelta
                  ? trf('已记录一次练习 · 本章估计掌握度 {0}% → {1}%', [Math.round(record.mastery_before!), Math.round(record.mastery_after!)])
                  : before != null && after != null && after !== before
                    ? trf('已记录一次练习 · 本章已练过 {0} → {1} 个知识点', [before, after])
                    : shown.progress_after
                      ? tr('已记录一次练习')
                      : tr('已记录一次练习 · 掌握情况待更多练习验证')}</span>
            </div>
            {error === record.event_id && <p role="alert" className={s.error}>
              {tr('暂时无法撤销这次记录，请重试。')}
            </p>}
            {(() => {
              const offer = record.counterfactual_offer ?? counterfactualOffer
              if (revoked || record.verdict === 'correct' || !offer || offer.eligible === false) {
                return null
              }
              return (
                <div className={s.counterfactualRow}>
                  <Button
                    size="sm"
                    variant="primary"
                    icon={<GitCompareArrows />}
                    loading={cfBusy === record.event_id}
                    disabled={cfBusy !== null}
                    onClick={() => void startCounterfactual(record, offer)}
                  >
                    {offer.label?.trim() || tr('做 1 道只改 1 个条件的对比题')}
                  </Button>
                </div>
              )
            })()}
          </div>
        )
      })}
    </div>
  )
}
