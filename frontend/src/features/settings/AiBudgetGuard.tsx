import { useEffect, useState } from 'react'
import { Button } from '../../ui/controls'
import { Dialog } from '../../ui/overlays'
import { Notice } from '../../ui/layout'
import { toast } from '../../ui/toast'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  consentAiOverage,
  formatTokens,
  type AiBudgetState,
} from '../../services/aiBudgetApi'

export const AI_BUDGET_EXCEEDED_EVENT = 'mnemox:ai-budget-exceeded'

/**
 * Global over-budget prompt. Any blocked LLM call dispatches this event; the
 * learner must explicitly consent before this month's calls resume.
 */
export function AiBudgetGuard() {
  const [budget, setBudget] = useState<AiBudgetState | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const onExceeded = (event: Event) => {
      const detail = (event as CustomEvent<{ budget?: AiBudgetState }>).detail
      if (detail?.budget) {
        setBudget(detail.budget)
        setError('')
      }
    }
    window.addEventListener(AI_BUDGET_EXCEEDED_EVENT, onExceeded)
    return () => window.removeEventListener(AI_BUDGET_EXCEEDED_EVENT, onExceeded)
  }, [])

  const agree = async () => {
    setBusy(true)
    setError('')
    try {
      await consentAiOverage()
      setBudget(null)
      toast.success('已同意本月继续使用预算外的 AI；刚才的操作请再试一次')
    } catch (err) {
      setError(getApiErrorMessage(err, '同意失败，请重试'))
    } finally {
      setBusy(false)
    }
  }

  const decline = () => {
    setBudget(null)
    toast.info('已暂停 AI 调用。你可以在 设置 › AI 预算 里调整额度或同意继续')
  }

  if (!budget) return null
  return (
    <Dialog
      open={Boolean(budget)}
      onOpenChange={open => { if (!open && !busy) decline() }}
      width={30}
      title="本月 AI 预算已用完"
      description="是否继续调用大模型？"
    >
      <div style={{ display: 'grid', gap: 14 }}>
        <Notice tone="warning" title="已超过本月预算">
          本月已用 {formatTokens(budget.used_tokens)} / {formatTokens(budget.monthly_token_limit)} Token。
          为免 Token 持续超支，AI 调用已暂停。
        </Notice>
        {error && <Notice tone="danger" title="操作失败">{error}</Notice>}
        <p style={{ margin: 0, fontSize: 13, color: 'var(--mx-text-2)', lineHeight: 1.6 }}>
          同意后，本自然月剩余时间将继续调用 AI（仍会记账）；不同意则不会发起任何大模型请求。
          也可以直接提高每月预算。
        </p>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <Button variant="ghost" disabled={busy} onClick={decline}>不同意，暂停调用</Button>
          <Button variant="primary" loading={busy} disabled={busy} onClick={() => void agree()}>
            同意，本月继续使用
          </Button>
        </div>
      </div>
    </Dialog>
  )
}
