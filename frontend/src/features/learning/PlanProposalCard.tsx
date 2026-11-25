import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { CalendarDays, CheckCircle2, ClipboardList } from 'lucide-react'
import { Button, toast } from '../../ui'
import type { ChatActionDraft } from '../../services/chatApi'
import { apiFetch, getApiErrorMessage } from '../../services/apiClient'
import { useLocaleStore } from '../../i18n'
import { usePlanProposal } from './usePlanProposal'
import { PlanProposalSheet } from './PlanProposalSheet'

export function PlanProposalCard({ draft }: { draft: ChatActionDraft }) {
  const en = useLocaleStore(s => s.locale) === 'en-US'
  const raw = draft.result?.proposal_id
  const id = typeof raw === 'number' && Number.isInteger(raw) && raw > 0 ? raw : null
  const plan = usePlanProposal(id)
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const status = plan.data?.status ?? 'pending'
  const options = plan.data?.payload.options ?? []
  const canOpen = id !== null && status === 'pending'
  const done = status === 'confirmed'
  const title = en ? 'Study plan options' : '学习方案草案'
  const message = {
    confirmed: en ? 'Plan created after confirmation' : '已确认并建立学习任务',
    dismissed: en ? 'Proposal dismissed' : '已放弃这份方案',
    superseded: en ? 'Replaced by a newer plan' : '已有更新的方案，这份已失效',
    expired: en ? 'Proposal expired' : '方案已过期',
    stale: en ? 'Proposal changed' : '方案已有新变化',
    pending: en ? 'Review first; nothing has been created yet.' : '请先查看完整任务，尚未建立目标或任务。',
  }[status]

  const dismiss = async () => {
    if (!canOpen || busy || id === null) return
    setBusy(true)
    try {
      await apiFetch(`/api/chat/action-drafts/${draft.id}/dismiss`, { method: 'POST' })
      await qc.invalidateQueries({ queryKey: ['plan-proposals', id] })
    } catch (error) {
      toast.error(getApiErrorMessage(error, en ? 'Could not dismiss plan' : '放弃学习方案失败'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section aria-label={title}
      style={{ border: '1px solid var(--mx-border)', borderRadius: 10, padding: 14,
        display: 'grid', gap: 10, background: 'var(--mx-surface)' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <ClipboardList size={17} aria-hidden />
        <strong>{title}</strong>
        {done && <CheckCircle2 size={16} aria-hidden />}
      </div>
      {id === null ? (
        <p role="alert">{en ? 'No plan is available. Ask the coach to try again.'
          : '没有可查看的方案，请让教练重新生成。'}</p>
      ) : plan.isLoading ? (
        <p role="status">{en ? 'Loading study options…' : '正在读取方案…'}</p>
      ) : plan.isError ? (
        <div role="alert">
          {getApiErrorMessage(plan.error, en ? 'Could not load study plan' : '无法加载学习方案')}
          <Button size="sm" onClick={() => void plan.refetch()}>{en ? 'Retry' : '重试'}</Button>
        </div>
      ) : (
        <>
          <div style={{ display: 'grid', gap: 8 }}>
            {options.map(option => (
              <div key={option.key} style={{ display: 'grid', gap: 3 }}>
                <div style={{ display: 'flex', gap: 7, alignItems: 'baseline' }}>
                  <strong>{option.label}</strong>
                  {option.recommended && <small>{en ? 'Recommended' : '推荐'}</small>}
                  <span style={{ color: 'var(--mx-text-3)', fontSize: 12, marginLeft: 'auto' }}>
                    {option.preview.tasks.length} {en ? 'tasks' : '个任务'}
                  </span>
                </div>
                <span style={{ color: 'var(--mx-text-3)', fontSize: 13 }}>
                  {option.summary}
                </span>
                {option.preview.finish_date && (
                  <span style={{ display: 'flex', gap: 5, alignItems: 'center',
                    color: 'var(--mx-text-3)', fontSize: 12 }}>
                    <CalendarDays size={12} aria-hidden />
                    {en ? 'Estimated finish' : '预计完成'}: {option.preview.finish_date}
                  </span>
                )}
              </div>
            ))}
          </div>
          <p style={{ color: 'var(--mx-text-3)', fontSize: 12, margin: 0 }}>
            {message}
          </p>
          {canOpen && (
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <Button size="sm" variant="primary" onClick={() => setOpen(true)}>
                {en ? 'Review full plan' : '查看完整方案'}
              </Button>
              <Button size="sm" variant="ghost" disabled={busy} loading={busy}
                onClick={() => void dismiss()}>
                {en ? 'Not this plan' : '不用这个方案'}
              </Button>
            </div>
          )}
          {open && (
            <PlanProposalSheet
              key={id} proposalId={id}
              onClose={() => setOpen(false)}
              onConfirmed={() => {
                void qc.invalidateQueries({ queryKey: ['plan-proposals', id] })
              }}
            />
          )}
        </>
      )}
    </section>
  )
}
