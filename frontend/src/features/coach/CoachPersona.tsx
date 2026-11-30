import { useRef, useState, useSyncExternalStore } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Sparkles } from 'lucide-react'
import { qk } from '../../app/queryClient'
import { useShell } from '../../app/shell/shellStore'
import { useAuthStore } from '../../stores/authStore'
import { tr, trf, useLocaleStore } from '../../i18n'
import {
  getCoachPersonaTemplates,
  getCoachPersonas,
  installCoachPersonaTemplate,
  updateCoachPreferences,
  type CoachPersona,
  type CoachPersonaTemplate,
} from '../../services/coachApi'
import { Badge, Button, Checkbox, Chip, Input, Notice, RadioCards, Skeleton, toast } from '../../ui'
import { useCompanion } from '../companion/companionStore'
import { CompanionArtwork } from '../companion/CompanionArtwork'
import s from './persona.module.css'
import importStyle from './personaImport.module.css'
import { PersonaImportDialog } from './PersonaImportDialog'
import { PersonaActions } from './PersonaActions'
import { PersonaQuotesPanel } from './PersonaQuotesPanel'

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
  const userId = useAuthStore(st => st.user?.id ?? null)
  const setOrbAppearance = useCompanion(st => st.setAppearance)
  const query = useCoachPersona()
  const templatesQuery = useQuery({
    queryKey: ['coach', 'persona-templates'],
    queryFn: () => getCoachPersonaTemplates(),
    enabled: typeof getCoachPersonaTemplates === 'function',
    staleTime: 60_000,
    retry: false,
  })
  const [pendingId, setPendingId] = useState<string | null>(null)
  const [importOpen, setImportOpen] = useState(false)
  const [installingId, setInstallingId] = useState<string | null>(null)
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
    void qc.invalidateQueries({ queryKey: ['coach', 'persona-templates'] })
  }

  const installTemplate = async (
    templateId: string,
    { userAddress, syncOrb }: { userAddress: string; syncOrb: boolean },
  ) => {
    if (installingId) return
    setInstallingId(templateId)
    try {
      const res = await installCoachPersonaTemplate(templateId, {
        user_address: userAddress.trim() || undefined,
        activate: true,
        sync_orb: syncOrb,
      })
      if (syncOrb && (res.orb_style || res.orb_name)) {
        setOrbAppearance({
          ...(res.orb_style ? { orbStyle: res.orb_style } : {}),
          ...(res.orb_name ? { orbName: res.orb_name } : {}),
        }, userId)
      }
      refresh()
      toast.success(trf('已启用「{0}」并同步专属语录库', [res.name]))
    } catch {
      toast.error(tr('启用角色模板失败，请稍后重试'))
    } finally {
      setInstallingId(null)
    }
  }

  const option = (item: CoachPersona) => ({
    value: item.id, disabled: pendingId !== null,
    title: <span className={s.title}>{item.name}{item.is_default && <Badge>{tr('默认')}</Badge>}</span>,
    description: <span className={s.description}><span>{item.intro}</span><span className={s.sample}>{item.sample}</span></span>,
  })
  const imported = query.data.filter(item => item.source !== 'preset')
  const templates = templatesQuery.data ?? []
  const activePersona = query.persona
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

      {templates.length > 0 && (
        <div className={importStyle.templateSection}>
          <h3>{tr('精神支柱角色模板（自带专属语录冷库）')}</h3>
          {templates.map(tpl => (
            <PersonaTemplateCard
              key={tpl.id}
              tpl={tpl}
              isCurrent={Boolean(tpl.installed_persona_id) && activePersona?.id === tpl.installed_persona_id}
              installing={installingId === tpl.id}
              disabled={installingId !== null && installingId !== tpl.id}
              onInstall={installTemplate}
            />
          ))}
        </div>
      )}

      {imported.length > 0 && <div className={importStyle.imported}>
        <h3>{tr('我的专属角色')}</h3>
        <RadioCards ariaLabel={tr('我导入的')} columns={1} value={pendingId ?? query.persona?.id ?? 'kind-mentor'}
          onValueChange={id => void select(id)} options={imported.map(option)} />
        {imported.map(item => <div className={importStyle.actions} key={item.id}>
          <span>{item.name}</span><PersonaActions persona={item} onChanged={refresh} />
        </div>)}
      </div>}

      {activePersona && (
        <PersonaQuotesPanel
          personaId={activePersona.id}
          personaName={activePersona.name}
          quoteCount={activePersona.quote_count ?? 0}
        />
      )}

      {importOpen && <PersonaImportDialog onClose={() => setImportOpen(false)} onSaved={refresh} />}
    </div>
  )
}

function PersonaTemplateCard({
  tpl,
  isCurrent,
  installing,
  disabled,
  onInstall,
}: {
  tpl: CoachPersonaTemplate
  isCurrent: boolean
  installing: boolean
  disabled: boolean
  onInstall: (templateId: string, options: { userAddress: string; syncOrb: boolean }) => Promise<void>
}) {
  const [userAddressDraft, setUserAddressDraft] = useState('')
  const [syncOrbOnInstall, setSyncOrbOnInstall] = useState(true)
  const installed = Boolean(tpl.installed_persona_id)

  return (
    <div className={importStyle.templateCard}>
      <div className={importStyle.templateArt}>
        <CompanionArtwork
          style={tpl.recommended_orb_style}
          displayName={tpl.recommended_orb_name}
          size="preview"
        />
      </div>
      <div className={importStyle.templateInfo}>
        <div className={importStyle.templateHead}>
          <strong>{tpl.work} {tpl.name}</strong>
          <Badge>{trf('{0} 条原著语录', [tpl.quote_count])}</Badge>
          {isCurrent && <Badge tone="success">{tr('当前使用中')}</Badge>}
        </div>
        <p className={importStyle.templateDesc}>{tpl.intro}</p>
        <p className={importStyle.templateSample}>「{tpl.sample}」</p>
      </div>
      <div className={importStyle.templateControls}>
        <div style={{ flex: '1 1 160px', maxWidth: 220 }}>
          <Input
            aria-label={trf('对你的称呼（{0}）', [tpl.name])}
            maxLength={20}
            value={userAddressDraft}
            onChange={e => setUserAddressDraft(e.target.value)}
            placeholder={
              tpl.default_user_address
                ? trf('怎么称呼你（如 {0} / 你的名字）', [tpl.default_user_address])
                : tr('怎么称呼你（选填）')
            }
          />
        </div>
        <Checkbox
          label={trf('同步切换{0}外观', [tpl.recommended_orb_name])}
          checked={syncOrbOnInstall}
          onCheckedChange={v => setSyncOrbOnInstall(Boolean(v))}
        />
        <Button
          size="sm"
          variant={isCurrent ? 'secondary' : 'primary'}
          icon={<Sparkles />}
          loading={installing}
          disabled={disabled}
          onClick={() => void onInstall(tpl.id, { userAddress: userAddressDraft, syncOrb: syncOrbOnInstall })}
        >
          {isCurrent ? tr('更新称呼与配置') : installed ? tr('切换并启用') : tr('一键启用')}
        </Button>
      </div>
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
