import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { apiFetch } from '../../services/apiClient'
import { reviewMemoryCandidate } from '../../services/memoryApi'
import type { MemoryEvent } from '../../services/chatApi'
import { Button, toast } from '../../ui'
import { useLocaleStore } from '../../i18n'
import s from './coach.module.css'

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
    <div className={s.memoryList} aria-label={en ? 'Learning memories from this turn' : '本轮学习记忆'}>
      {visible.map(event => {
        const auto = event.action === 'auto_remembered'
        return (
          <div key={event.id} className={s.memoryItem} data-kind={auto ? 'auto' : 'pending'}>
            <span className={s.memoryTag}>
              {en
                ? (auto ? 'Remembered' : 'Pending memory')
                : (auto ? '已自动记住' : '待确认记忆')}
            </span>
            <span className={s.memoryText}>{event.value}</span>
            <span className={s.memoryActions}>
              {auto ? (
                <Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => void decide(event, 'undo')}>
                  {en ? 'Undo' : '撤销'}
                </Button>
              ) : (
                <>
                  <Button size="sm" variant="soft" disabled={busy !== null} onClick={() => void decide(event, 'confirm')}>
                    {en ? 'Confirm' : '确认'}
                  </Button>
                  <Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => void decide(event, 'ignore')}>
                    {en ? 'Incorrect' : '不对'}
                  </Button>
                </>
              )}
            </span>
          </div>
        )
      })}
    </div>
  )
}
