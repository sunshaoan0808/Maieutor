import { useRef, useState, useSyncExternalStore } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { qk } from '../../app/queryClient'
import { useShell } from '../../app/shell/shellStore'
import { tr, trf, useLocaleStore } from '../../i18n'
import { getCoachPersonas, updateCoachPreferences, type CoachPersona } from '../../services/coachApi'
import { Badge, Button, Chip, Notice, RadioCards, Skeleton, toast } from '../../ui'
import s from './persona.module.css'
import importStyle from './personaImport.module.css'
import { PersonaImportDialog } from './PersonaImportDialog'
import { PersonaActions } from './PersonaActions'

const narrowQuery = '(max-width: 620px)'
const narrowSnapshot = () => window.matchMedia?.(narrowQuery).matches ?? false
function subscribeWidth(listener: () => void) {
  const media = window.matchMedia?.(narrowQuery)
  media?.addEventListener('change', listener)
  return () => media?.removeEventListener('change', listener)
}

export function useCoachPersona() {
  const locale = useLocaleStore(state => state.locale)
  const query = useQuery({
    queryKey: [...qk.coachPersonas, locale],
    queryFn: getCoachPersonas,
    staleTime: 30_000,
  })
  return {
    ...query,
    locale,
    persona: query.data?.find(item => item.active),
  }
}

export function CoachPersonaSelector() {
  const qc = useQueryClient()
  const query = useCoachPersona()
  const [pendingId, setPendingId] = useState<string | null>(null)
  const [importOpen, setImportOpen] = useState(false)
  const inFlight = useRef(false)
  const narrow = useSyncExternalStore(subscribeWidth, narrowSnapshot, () => false)

  if (query.isLoading) return <Skeleton height={180} radius={12} />
  if (!query.data) return (
    <Notice tone="danger">
      {tr('没能读取教练性格，请重试。')}
      <Button variant="ghost" size="sm" onClick={() => void query.refetch()}>{tr('重试')}</Button>
    </Notice>
  )

  const select = async (id: string) => {
    if (inFlight.current || id === query.persona?.id) return
    inFlight.current = true
    setPendingId(id)
    try {
      const updated = await updateCoachPreferences({ persona_id: id })
      if (!updated) throw new Error(tr('切换教练性格失败，请重试。'))
      // PATCH returns stored preferences, not calculated reminder state.
      // Preserve the latter until the next GET recomputes it.
      qc.setQueryData(qk.coachPreferences, (previous: typeof updated | undefined) => ({
        ...previous, ...updated,
        today_nudges_sent: previous?.today_nudges_sent,
        today_nudge_cap: previous?.today_nudge_cap,
        ai_model_call_cap: previous?.ai_model_call_cap,
        next_window_at: previous?.next_window_at,
        windows: previous?.windows,
        study_window_time: previous?.study_window_time,
        study_window_default: previous?.study_window_default,
        dependency_notice_due: previous?.dependency_notice_due,
      }))
      qc.setQueriesData<CoachPersona[]>({ queryKey: qk.coachPersonas },
        items => items?.map(item => ({ ...item, active: item.id === id })))
      const name = query.data?.find(item => item.id === id)?.name ?? ''
      toast.success(trf('已切换为「{0}」，从下一条回复开始', [name]))
    } catch {
      toast.error(tr('切换教练性格失败，请重试。'))
    } finally {
      setPendingId(null)
      inFlight.current = false
    }
  }

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: qk.coachPersonas })
    void qc.invalidateQueries({ queryKey: qk.coachPreferences })
  }
  const option = (item: CoachPersona) => ({
    value: item.id, disabled: pendingId !== null,
    title: <span className={s.title}>{item.name}{item.is_default && <Badge>{tr('默认')}</Badge>}</span>,
    description: <span className={s.description}><span>{item.intro}</span><span className={s.sample}>{item.sample}</span></span>,
  })
  const imported = query.data.filter(item => item.source !== 'preset')
  return (
    <div className={s.selector} aria-busy={pendingId !== null}>
      <div className={importStyle.toolbar}><Button size="sm" variant="secondary" onClick={() => setImportOpen(true)}>{tr('导入人格卡')}</Button></div>
      <RadioCards
        ariaLabel={tr('教练性格')}
        columns={narrow ? 1 : 3}
        value={pendingId ?? query.persona?.id ?? 'kind-mentor'}
        onValueChange={id => void select(id)}
        options={query.data.filter(item => item.source === 'preset').map(option)}
      />
      {imported.length > 0 && <div className={importStyle.imported}>
        <h3>{tr('我导入的')}</h3>
        <RadioCards ariaLabel={tr('我导入的')} columns={1} value={pendingId ?? query.persona?.id ?? 'kind-mentor'}
          onValueChange={id => void select(id)} options={imported.map(option)} />
        {imported.map(item => <div className={importStyle.actions} key={item.id}>
          <span>{item.name}</span><PersonaActions persona={item} onChanged={refresh} />
        </div>)}
      </div>}
      {importOpen && <PersonaImportDialog onClose={() => setImportOpen(false)} onSaved={refresh} />}
    </div>
  )
}

export function CoachPersonaName() {
  const { persona } = useCoachPersona()
  const openSettings = useShell(state => state.openSettings)
  return <Chip onClick={() => openSettings('coach')}>{persona?.name ?? tr('温和前辈')}</Chip>
}

export function CoachPersonaGreeting() {
  const { persona } = useCoachPersona()
  // With no grounded continuation concept, use a generic greeting. It is display-only.
  return <>{persona?.greeting ?? tr('今天想从哪里开始？')}</>
}
