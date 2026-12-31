import { useEffect, useState, type CSSProperties } from 'react'
import { Check, X } from 'lucide-react'
import { Button, toast } from '../../ui'
import {
  approveAiAction,
  listPendingAiActionsForConversation,
  rejectAiAction,
  type AiAction,
} from '../../services/aiPermissionApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { tr } from '../../i18n'

interface PendingActionsBannerProps {
  conversationId: number
  /** 每轮对话结束后变化，用来重新拉取本轮新产生的待确认动作 */
  refreshKey?: string | number
}

const cardStyle: CSSProperties = {
  display: 'flex',
  flexDirection: 'column',
  gap: 8,
  minWidth: 0,
  marginTop: 12,
  padding: '0.65rem 0.8rem',
  border: '1px solid var(--mx-border)',
  borderRadius: 'var(--mx-r-control, 10px)',
  background: 'var(--mx-surface)',
  color: 'var(--mx-text)',
}

const rowStyle: CSSProperties = {
  display: 'flex',
  flexWrap: 'wrap',
  alignItems: 'center',
  justifyContent: 'space-between',
  gap: 8,
  minWidth: 0,
}

const summaryStyle: CSSProperties = {
  flex: '1 1 10rem',
  minWidth: 0,
  overflowWrap: 'anywhere',
  fontSize: 'var(--mx-type-meta)',
  fontWeight: 580,
}

const toolStyle: CSSProperties = {
  display: 'block',
  marginTop: 2,
  color: 'var(--mx-text-3)',
  fontSize: 'var(--mx-type-caption)',
  fontWeight: 400,
}

const actionsStyle: CSSProperties = {
  display: 'flex',
  flexShrink: 0,
  gap: 6,
}

export function PendingActionsBanner({ conversationId, refreshKey }: PendingActionsBannerProps) {
  const [actions, setActions] = useState<AiAction[]>([])
  const [busyId, setBusyId] = useState<number | null>(null)

  useEffect(() => {
    let cancelled = false
    setActions([])
    listPendingAiActionsForConversation(conversationId)
      .then(rows => {
        if (!cancelled) setActions(rows)
      })
      .catch(() => {
        if (!cancelled) setActions([])
      })
    return () => {
      cancelled = true
    }
  }, [conversationId, refreshKey])

  if (actions.length === 0) return null

  function removeAction(id: number) {
    setActions(current => current.filter(item => item.id !== id))
  }

  async function approve(action: AiAction) {
    setBusyId(action.id)
    try {
      const result = await approveAiAction(action.id)
      removeAction(action.id)
      if (result.status === 'failed') {
        toast.error(result.error || tr('执行失败，已标记为失败'))
      } else {
        toast.success(tr('已批准执行'))
      }
    } catch (cause) {
      toast.error(getApiErrorMessage(cause, tr('批准失败')))
    } finally {
      setBusyId(null)
    }
  }

  async function reject(action: AiAction) {
    setBusyId(action.id)
    try {
      await rejectAiAction(action.id)
      removeAction(action.id)
      toast.success(tr('已拒绝'))
    } catch (cause) {
      toast.error(getApiErrorMessage(cause, tr('拒绝失败')))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <section style={cardStyle} aria-label={tr('待确认动作')}>
      {actions.map(action => (
        <div key={action.id} style={rowStyle}>
          <span style={summaryStyle}>
            {action.summary || action.tool}
            <span style={toolStyle}>{action.tool}</span>
          </span>
          <div style={actionsStyle}>
            <Button
              size="sm"
              variant="primary"
              icon={<Check />}
              disabled={busyId !== null}
              onClick={() => void approve(action)}
            >
              {tr('批准')}
            </Button>
            <Button
              size="sm"
              icon={<X />}
              disabled={busyId !== null}
              onClick={() => void reject(action)}
            >
              {tr('拒绝')}
            </Button>
          </div>
        </div>
      ))}
    </section>
  )
}
