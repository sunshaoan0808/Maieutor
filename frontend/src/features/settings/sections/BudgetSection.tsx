import { useEffect, useState } from 'react'
import { Button, Input, Notice, Spinner, toast } from '../../../ui'
import { getApiErrorMessage } from '../../../services/apiClient'
import {
  consentAiOverage,
  formatTokens,
  getAiBudget,
  revokeAiOverage,
  saveAiBudget,
  type AiBudgetState,
} from '../../../services/aiBudgetApi'

export function BudgetSection() {
  const [budget, setBudget] = useState<AiBudgetState | null>(null)
  const [limit, setLimit] = useState('')
  const [enabled, setEnabled] = useState(true)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const apply = (state: AiBudgetState) => {
    setBudget(state)
    setLimit(String(state.monthly_token_limit))
    setEnabled(state.enabled)
  }

  useEffect(() => {
    let cancelled = false
    getAiBudget()
      .then(state => { if (!cancelled) apply(state) })
      .catch(err => { if (!cancelled) setError(getApiErrorMessage(err, '预算加载失败')) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [])

  const save = async () => {
    const value = Number(limit)
    if (!Number.isFinite(value) || value < 10_000) {
      setError('预算至少为 10,000 Token')
      return
    }
    setBusy(true)
    setError('')
    try {
      apply(await saveAiBudget({ monthly_token_limit: Math.round(value), enabled }))
      toast.success('预算已保存')
    } catch (err) {
      setError(getApiErrorMessage(err, '保存失败，请重试'))
    } finally {
      setBusy(false)
    }
  }

  const consent = async () => {
    setBusy(true)
    setError('')
    try {
      apply(await consentAiOverage())
      toast.success('已同意本月继续使用')
    } catch (err) {
      setError(getApiErrorMessage(err, '操作失败，请重试'))
    } finally {
      setBusy(false)
    }
  }

  const revoke = async () => {
    setBusy(true)
    setError('')
    try {
      apply(await revokeAiOverage())
      toast.success('已撤回超额同意')
    } catch (err) {
      setError(getApiErrorMessage(err, '操作失败，请重试'))
    } finally {
      setBusy(false)
    }
  }

  if (loading) return <Spinner />
  if (!budget) return error ? <Notice tone="danger" title="加载失败">{error}</Notice> : null

  const percent = Math.min(100, Math.max(0, budget.usage_percent))
  const usedLabel = `${formatTokens(budget.used_tokens)} / ${formatTokens(budget.monthly_token_limit)} Token`

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <p style={{ margin: 0, fontSize: 13, color: 'var(--mx-text-2)', lineHeight: 1.6 }}>
        全 App 所有 AI 功能（对话、出题、抽卡、摘要等）共享这一份每月 Token 预算。
        超出后会先提醒你，只有你同意才继续调用模型；不同意就不会再发 LLM 请求。
      </p>

      {error && <Notice tone="danger" title="操作失败">{error}</Notice>}

      <div style={{ display: 'grid', gap: 6 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
          <strong>{budget.period} 本月用量</strong>
          <span>{usedLabel}</span>
        </div>
        <div style={{ height: 8, borderRadius: 999, background: 'var(--mx-surface-3)', overflow: 'hidden' }}>
          <div style={{
            width: `${percent}%`,
            height: '100%',
            background: budget.blocked ? 'var(--mx-danger)' : budget.exceeded ? 'var(--mx-warning)' : 'var(--mx-text)',
          }} />
        </div>
        <span style={{ fontSize: 12, color: 'var(--mx-text-3)' }}>
          已用 {budget.usage_percent}% · 调用 {budget.calls} 次 · 约 ${budget.cost_usd.toFixed(4)}
        </span>
      </div>

      {budget.blocked && (
        <Notice tone="danger" title="已超预算，AI 调用已暂停">
          <div style={{ display: 'grid', gap: 10 }}>
            <span>同意本月继续使用，或提高下面的每月预算。</span>
            <div>
              <Button variant="primary" loading={busy} disabled={busy} onClick={() => void consent()}>
                同意本月继续使用
              </Button>
            </div>
          </div>
        </Notice>
      )}
      {budget.exceeded && budget.overage_consent && (
        <Notice tone="warning" title="已超出预算，但你已同意继续">
          <div style={{ display: 'grid', gap: 10 }}>
            <span>当前仍可调用 AI，用量会继续累计。</span>
            <div>
              <Button variant="ghost" loading={busy} disabled={busy} onClick={() => void revoke()}>
                撤回同意并暂停调用
              </Button>
            </div>
          </div>
        </Notice>
      )}

      <label style={{ display: 'grid', gap: 6, fontSize: 13 }}>
        <span>每月 Token 预算上限（最低 10,000）</span>
        <Input
          type="number"
          min={10000}
          step={10000}
          value={limit}
          disabled={busy}
          onChange={event => setLimit(event.target.value)}
        />
        <span style={{ fontSize: 12, color: 'var(--mx-text-3)' }}>
          当前约 {formatTokens(Number(limit) || 0)} Token / 月
        </span>
      </label>

      <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13 }}>
        <input
          type="checkbox"
          checked={enabled}
          disabled={busy}
          onChange={event => setEnabled(event.target.checked)}
        />
        <span>启用预算管理（关闭后不做限制，仍会记录用量）</span>
      </label>

      <div>
        <Button variant="primary" loading={busy} disabled={busy} onClick={() => void save()}>
          保存预算
        </Button>
      </div>
    </div>
  )
}
