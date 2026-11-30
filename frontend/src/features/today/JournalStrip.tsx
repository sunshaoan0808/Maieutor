import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, NotebookPen, X } from 'lucide-react'
import { getYesterdayJournal, restoreSleepMemory, undoSleepMemory, type RememberedMemory } from '../../services/coachJournalApi'
import { toast } from '../../ui'
import { tr, trf } from '../../i18n'
import { useAuthStore } from '../../stores/authStore'
import s from './journalStrip.module.css'

/**
 * Compact single-line memory audit bar on Today:
 * only appears when last night's sleep review added auto-confirmed or pending memories,
 * preserving one-click undo without cluttering the primary focus viewport.
 */
export function JournalStrip() {
  const navigate = useNavigate()
  const userId = useAuthStore(st => st.user?.id)
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({
    queryKey: ['coach', 'journal', 'yesterday', userId],
    queryFn: getYesterdayJournal,
    enabled: userId != null,
    staleTime: 60_000,
  })
  const [expanded, setExpanded] = useState(false)
  const [hidden, setHidden] = useState<number[]>([])
  const [working, setWorking] = useState<number[]>([])

  useEffect(() => {
    setExpanded(false)
    setHidden([])
  }, [data?.id, data?.local_date, userId])

  if (isLoading || !data) return null
  const remembered = (data.remembered ?? []).filter(m => !hidden.includes(m.id))
  const pendingCount = Number(data.pending_count ?? 0)
  if (remembered.length === 0 && pendingCount === 0) return null

  const undo = async (memory: RememberedMemory) => {
    setHidden(v => [...v, memory.id])
    setWorking(v => [...v, memory.id])
    try {
      await undoSleepMemory(memory.id)
      await qc.invalidateQueries({ queryKey: ['coach', 'journal'] })
      await qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
      toast.success(tr('已撤销，30 天内不会再提这件事'), {
        actions: [{ label: tr('撤回'), onClick: () => void restore(memory) }],
        duration: 5000,
      })
    } catch {
      setHidden(v => v.filter(id => id !== memory.id))
      toast.error(tr('撤销没成功，请再试一次'))
    } finally {
      setWorking(v => v.filter(id => id !== memory.id))
    }
  }
  const restore = async (memory: RememberedMemory) => {
    try {
      await restoreSleepMemory(memory.id)
      setHidden(v => v.filter(id => id !== memory.id))
      void qc.invalidateQueries({ queryKey: ['coach', 'journal'] })
      void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
    } catch {
      toast.error(tr('恢复失败'))
    }
  }

  const summaryParts: string[] = []
  if (remembered.length > 0) summaryParts.push(trf('昨晚记住了 {0} 条', [remembered.length]))
  if (pendingCount > 0) summaryParts.push(trf('{0} 条待确认', [pendingCount]))

  return (
    <section className={s.strip} aria-label={tr('昨晚记忆变更')}>
      <button type="button" className={s.toggle} aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>
        <NotebookPen size={15} aria-hidden="true" />
        <span className={s.head}>{summaryParts.join(' · ')}</span>
        <span className={s.preview}>{tr('查看 / 撤销')}</span>
        {expanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
      </button>
      {expanded && (
        <div className={s.body}>
          {remembered.length > 0 && (
            <div className={s.chips}>
              {remembered.map(memory => (
                <span className={s.memory} key={memory.id} title={memory.value}>
                  <span>{memory.value}</span>
                  <button
                    type="button"
                    disabled={working.includes(memory.id)}
                    onClick={() => void undo(memory)}
                    aria-label={tr('不记这条')}
                  >
                    <X size={13} />
                  </button>
                </span>
              ))}
            </div>
          )}
          <div className={s.links}>
            {pendingCount > 0 && (
              <button type="button" className={s.link} onClick={() => navigate('/memory?tab=staged')}>
                {trf('去确认 {0} 条待定记忆', [pendingCount])} →
              </button>
            )}
            <button type="button" className={s.link} onClick={() => navigate('/memory?tab=journal')}>
              {tr('全部手记')} →
            </button>
          </div>
        </div>
      )}
    </section>
  )
}
