import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { apiFetch } from '../../services/apiClient'
import { reviewMemoryCandidate } from '../../services/memoryApi'
import type { MemoryEvent } from '../../services/chatApi'
import { toast } from '../../ui'
import { useLocaleStore } from '../../i18n'

/** A digest produces candidate chips; the user can undo or approve in place. */
export function MemoryChips({ events }: { events: MemoryEvent[] }) {
  const en = useLocaleStore(s => s.locale) === 'en-US'
  const client = useQueryClient()
  const [dismissed, setDismissed] = useState<number[]>([])
  const [busy, setBusy] = useState<number | null>(null)
  const visible = events.filter(event => !dismissed.includes(event.id) &&
    event.status !== 'ignored' && event.review_status !== 'ignored')
  if (!visible.length) return null
  const decide = async (event: MemoryEvent, choice: 'confirm' | 'ignore' | 'undo') => {
    setBusy(event.id)
    try {
      if (choice === 'undo') {
        await apiFetch(`/api/memory/memories/${event.memory_id}/undo-auto`, { method: 'POST' })
      } else {
        const outcome = await reviewMemoryCandidate(event.memory_id, choice)
        if (!outcome) throw new Error(en ? 'Memory was not updated' : '记忆状态未更新')
      }
      setDismissed(previous => [...previous, event.id])
      void client.invalidateQueries({ queryKey: ['memories'] })
      toast.success(en ? (choice === 'undo' ? 'Automatic memory undone' : choice === 'confirm' ? 'Memory confirmed' : 'Memory ignored') : (choice === 'undo' ? '已撤销自动记忆' : choice === 'confirm' ? '已确认记忆' : '已忽略记忆'))
    } catch {
      toast.error(en ? 'Unable to update memory; use the Memories page' : '更新记忆失败，请在记忆页处理')
    } finally {
      setBusy(null)
    }
  }
  return (
    <div style={{ marginTop: 8, display: 'grid', gap: 6 }} aria-label={en ? 'Learning memories from this turn' : '本轮学习记忆'}>
      {visible.map(event => (
        <div key={event.id} style={{ display: 'flex', flexWrap: 'wrap', gap: 8, fontSize: 12 }}>
          <span>{en ? (event.action === 'auto_remembered' ? 'Automatically remembered' : 'Memory awaiting confirmation') : (event.action === 'auto_remembered' ? '已自动记住' : '待确认记忆')}：{event.value}</span>
          {event.action === 'auto_remembered' ? (
            <button type="button" disabled={busy !== null} onClick={() => void decide(event, 'undo')}>{en ? 'Undo' : '撤销'}</button>
          ) : (
            <>
              <button type="button" disabled={busy !== null} onClick={() => void decide(event, 'confirm')}>{en ? 'Confirm' : '确认'}</button>
              <button type="button" disabled={busy !== null} onClick={() => void decide(event, 'ignore')}>{en ? 'Incorrect' : '不对'}</button>
            </>
          )}
        </div>
      ))}
    </div>
  )
}
