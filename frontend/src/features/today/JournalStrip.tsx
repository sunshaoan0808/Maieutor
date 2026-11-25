import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, NotebookPen, X } from 'lucide-react'
import { getYesterdayJournal, restoreSleepMemory, undoSleepMemory, type RememberedMemory } from '../../services/coachJournalApi'
import { toast } from '../../ui'
import { tr } from '../../i18n'
import { useAuthStore } from '../../stores/authStore'
import s from './journalStrip.module.css'

const expandedKey = (userId: number | undefined, day: string) => `mnemox_journal_expanded:${userId ?? 0}:${day}`

export function JournalStrip() {
  const navigate = useNavigate()
  const userId = useAuthStore(st => st.user?.id)
  const qc = useQueryClient()
  const { data, isLoading } = useQuery({ queryKey: ['coach', 'journal', 'yesterday', userId], queryFn: getYesterdayJournal, enabled: userId != null, staleTime: 60_000 })
  const [expanded, setExpanded] = useState(false)
  const [hidden, setHidden] = useState<number[]>([])
  const [working, setWorking] = useState<number[]>([])

  useEffect(() => {
    if (!data) return
    const key = expandedKey(userId, data.local_date)
    const first = localStorage.getItem(key) === null
    setExpanded(first)
    if (first) localStorage.setItem(key, 'seen')
    setHidden([])
  }, [data?.id, data?.local_date, userId])

  if (isLoading || !data) return null
  const remembered = (data.remembered ?? []).filter(m => !hidden.includes(m.id))
  const undo = async (memory: RememberedMemory) => {
    setHidden(v => [...v, memory.id])
    setWorking(v => [...v, memory.id])
    try {
      await undoSleepMemory(memory.id)
      await qc.invalidateQueries({ queryKey: ['coach', 'journal'] })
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
    } catch { toast.error(tr('恢复失败')) }
  }
  return (
    <section className={s.strip} aria-label={tr('昨天的手记')}>
      <button type="button" className={s.toggle} aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>
        <NotebookPen size={17} aria-hidden="true" />
        <span className={s.head}>{tr('昨天的手记')} · {data.local_date}</span>
        {!expanded && <span className={s.preview}>{data.body}</span>}
        {expanded ? <ChevronUp size={17} /> : <ChevronDown size={17} />}
      </button>
      {expanded && <div className={s.body}>
        <p>{data.body}</p>
        <div className={s.chips} aria-label={tr('学习依据')}>
          {(data.evidence_refs ?? []).slice(0, 8).map(e => <span key={`${e.source}:${e.version}`} className={s.source} title={`${e.source} · ${e.version}`}>{e.label ?? e.source}</span>)}
        </div>
        {(remembered.length > 0 || (data.pending_count ?? 0) > 0) && <div className={s.remembered}>
          <strong>{tr('昨晚记住了')}：</strong>
          <div className={s.chips}>{remembered.map(memory => <span className={s.memory} key={memory.id} title={memory.value}>
            <span>{memory.value}</span>
            <button type="button" disabled={working.includes(memory.id)} onClick={() => void undo(memory)} aria-label={tr('不记这条')}><X size={13} /></button>
          </span>)}</div>
          {(data.pending_count ?? 0) > 0 && <button type="button" className={s.link} onClick={() => navigate('/memory?tab=staged')}>{data.pending_count} {tr('条等你确认')} →</button>}
        </div>}
        <button type="button" className={s.link} onClick={() => navigate('/memory?tab=journal')}>{tr('全部手记')} →</button>
      </div>}
    </section>
  )
}
