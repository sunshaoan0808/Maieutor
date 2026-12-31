import { useEffect, useState, type CSSProperties } from 'react'
import { Check, X } from 'lucide-react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, Notice, toast } from '../../../ui'
import {
  approveAiAction, getAiPermission, listPendingAiActions, rejectAiAction, setAiPermission,
  type AiAction, type AiPermission, type AiPermissionMode,
} from '../../../services/aiPermissionApi'
import { getApiErrorMessage } from '../../../services/apiClient'
import { tr, trf } from '../../../i18n'
import { Group, settingsStyles as shared } from '../SettingsDialog'

const PERMISSION_KEY = ['ai-permission'] as const
const ACTIONS_KEY = ['ai-actions', 'pending'] as const
const ACTIONS_LIMIT = 20

const MODES: Array<{ id: AiPermissionMode; label: string; hint: string }> = [
  { id: 'readonly', label: '只读', hint: 'AI 只能查询，任何修改都会被拒绝' },
  { id: 'confirm', label: '需确认', hint: 'AI 想改数据时会先生成待确认动作，你在下方点批准后才会执行' },
  { id: 'manage', label: '可管理', hint: 'AI 可直接修改，并保留审计日志。适合完全信任时使用' },
]

const MODE_LABELS: Record<AiPermissionMode, string> = {
  readonly: '只读',
  confirm: '需确认',
  manage: '可管理',
}

const cardBase: CSSProperties = {
  display: 'flex',
  flexDirection: 'column',
  gap: 4,
  minWidth: 0,
  padding: '0.65rem 0.8rem',
  border: '1px solid var(--mx-border)',
  borderRadius: 'var(--mx-r-control, 10px)',
  background: 'var(--mx-surface)',
  color: 'var(--mx-text)',
  textAlign: 'start',
  cursor: 'pointer',
}

function cardStyle(active: boolean): CSSProperties {
  if (!active) return cardBase
  return {
    ...cardBase,
    borderColor: 'var(--mx-border-strong, var(--mx-border))',
    background: 'var(--mx-ink-soft, var(--mx-surface))',
    boxShadow: 'inset 0 0 0 1px var(--mx-border-strong, var(--mx-border))',
  }
}

const subtleText: CSSProperties = {
  margin: 0,
  color: 'var(--mx-text-3)',
  fontSize: 'var(--mx-type-caption)',
  lineHeight: 1.55,
}

function isConflict(cause: unknown): boolean {
  return typeof cause === 'object' && cause !== null
    && (cause as { status?: unknown }).status === 409
}

export function AiPermissionPanel() {
  const queryClient = useQueryClient()
  const permissionQuery = useQuery({ queryKey: PERMISSION_KEY, queryFn: getAiPermission })
  const actionsQuery = useQuery({ queryKey: ACTIONS_KEY, queryFn: () => listPendingAiActions(ACTIONS_LIMIT) })

  const [mode, setMode] = useState<AiPermissionMode>('readonly')
  const [savingMode, setSavingMode] = useState<AiPermissionMode | null>(null)
  const [busyAction, setBusyAction] = useState<number | null>(null)
  const [actionNotice, setActionNotice] = useState<{ tone: 'warning' | 'danger'; text: string } | null>(null)

  useEffect(() => {
    if (permissionQuery.data) setMode(permissionQuery.data.mode)
  }, [permissionQuery.data])

  async function changeMode(next: AiPermissionMode) {
    if (savingMode !== null || next === mode) return
    const previous = mode
    setMode(next)
    setSavingMode(next)
    try {
      const result = await setAiPermission(next)
      setMode(result.mode)
      queryClient.setQueryData<AiPermission>(PERMISSION_KEY, result)
      toast.success(trf('已切换为「{0}」', [MODE_LABELS[result.mode]]))
    } catch (cause) {
      setMode(previous)
      toast.error(getApiErrorMessage(cause, tr('切换 AI 权限失败')))
    } finally {
      setSavingMode(null)
    }
  }

  function removeAction(id: number) {
    queryClient.setQueryData<AiAction[]>(ACTIONS_KEY, old => (old ? old.filter(item => item.id !== id) : old))
  }

  async function approve(action: AiAction) {
    setBusyAction(action.id)
    setActionNotice(null)
    try {
      const result = await approveAiAction(action.id)
      removeAction(action.id)
      if (result.status === 'failed') {
        setActionNotice({ tone: 'warning', text: result.error || tr('执行失败，已标记为失败') })
        toast.error(result.error || tr('执行失败，已标记为失败'))
      } else {
        toast.success(tr('已批准'))
      }
    } catch (cause) {
      if (isConflict(cause)) {
        setActionNotice({ tone: 'warning', text: tr('这条已被处理') })
        toast.warning(tr('这条已被处理'))
        await actionsQuery.refetch()
      } else {
        const text = getApiErrorMessage(cause, tr('批准失败'))
        setActionNotice({ tone: 'danger', text })
        toast.error(text)
      }
    } finally {
      setBusyAction(null)
    }
  }

  async function reject(action: AiAction) {
    setBusyAction(action.id)
    setActionNotice(null)
    try {
      await rejectAiAction(action.id)
      removeAction(action.id)
      toast.success(tr('已拒绝'))
    } catch (cause) {
      if (isConflict(cause)) {
        setActionNotice({ tone: 'warning', text: tr('这条已被处理') })
        toast.warning(tr('这条已被处理'))
        await actionsQuery.refetch()
      } else {
        const text = getApiErrorMessage(cause, tr('拒绝失败'))
        setActionNotice({ tone: 'danger', text })
        toast.error(text)
      }
    } finally {
      setBusyAction(null)
    }
  }

  const actions = actionsQuery.data ?? []

  return (
    <>
      <Group title={tr('AI 写权限')} desc={tr('决定 AI 能否修改你的学习数据。随时可以调整。')}>
        {permissionQuery.isError && (
          <Notice tone="warning" actions={<Button size="sm" onClick={() => void permissionQuery.refetch()}>{tr('重试')}</Button>}>
            {tr('AI 权限暂时无法读取')}
          </Notice>
        )}
        <div
          role="radiogroup"
          aria-label={tr('AI 写权限')}
          style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(9rem, 1fr))', gap: 8, marginBottom: 10 }}
        >
          {MODES.map(item => {
            const active = mode === item.id
            return (
              <button
                key={item.id}
                type="button"
                role="radio"
                aria-checked={active}
                disabled={savingMode !== null}
                onClick={() => void changeMode(item.id)}
                style={cardStyle(active)}
              >
                <span style={{ fontWeight: 620 }}>{tr(item.label)}</span>
                <small style={subtleText}>{tr(item.hint)}</small>
              </button>
            )
          })}
        </div>
        {mode === 'readonly' && (
          <p style={subtleText}>{tr('当前只读，AI 不会发起新的修改请求。')}</p>
        )}
      </Group>

      <Group title={tr('待确认动作')} desc={tr('AI 发起、等待你确认的修改。批准后才会执行。')}>
        {actionNotice && (
          <Notice
            tone={actionNotice.tone}
            role={actionNotice.tone === 'danger' ? 'alert' : 'status'}
            className={shared.testResult}
          >
            {actionNotice.text}
          </Notice>
        )}

        {actionsQuery.isError ? (
          <Notice tone="warning" actions={<Button size="sm" onClick={() => void actionsQuery.refetch()}>{tr('重试')}</Button>}>
            {tr('待确认动作暂时无法读取')}
          </Notice>
        ) : actionsQuery.isPending ? (
          <p style={subtleText}>{tr('正在读取…')}</p>
        ) : actions.length === 0 ? (
          <p style={subtleText}>{tr('暂无待确认动作')}</p>
        ) : (
          <div className={shared.rows}>
            {actions.map(action => (
              <div key={action.id} className={shared.row}>
                <div className={shared.rowText}>
                  <span style={{ display: 'block', fontSize: 'var(--mx-type-meta)', fontWeight: 580 }}>
                    {action.summary}
                  </span>
                  <span style={{ ...subtleText, display: 'block', marginTop: 2 }}>{action.tool}</span>
                </div>
                <div className={shared.rowControl}>
                  <Button
                    size="sm"
                    variant="primary"
                    icon={<Check />}
                    disabled={busyAction !== null}
                    onClick={() => void approve(action)}
                  >
                    {tr('批准')}
                  </Button>
                  <Button
                    size="sm"
                    icon={<X />}
                    disabled={busyAction !== null}
                    onClick={() => void reject(action)}
                  >
                    {tr('拒绝')}
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
      </Group>
    </>
  )
}
