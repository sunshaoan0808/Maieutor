import { useState } from 'react'
import { CoachPersonaSelector } from '../../coach/CoachPersona'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, Checkbox, Field, Input, Notice, Segmented, Select, Skeleton, SwitchField, toast } from '../../../ui'
import { getCoachPreferences, updateCoachPreferences, type CoachPreferences } from '../../../services/coachApi'
import { getAllProviders } from '../../../services/aiSettingsApi'
import { invalidateZoneQueries } from '../../../services/browserTimeZone'
import { isDesktopCoachNotificationAvailable } from '../../../services/desktopCoach'
import { qk } from '../../../app/queryClient'
import { Group, Row, Rows, settingsStyles as s } from '../SettingsDialog'
import { useCompanion } from '../../companion/companionStore'
import { useShell } from '../../../app/shell/shellStore'
import { tr, trf } from '../../../i18n'
import { parseServerTime } from '../../../lib/dates'

const CHANNELS = [
  { value: 'chat_inline', label: '对话里' },
  { value: 'in_app_nudge', label: '应用内提醒' },
  { value: 'agent_panel', label: '「今天」页面' },
  { value: 'desktop_notification', label: '桌面通知' },
]
const CAPS = { quiet: 0, medium: 3, active: 5 }
function deviceZone(): string {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC' } catch { return 'UTC' }
}

export function CoachSection() {
  const qc = useQueryClient()
  const orbEnabled = useCompanion(st => st.enabled)
  const setOrbEnabled = useCompanion(st => st.setEnabled)
  const q = useQuery({ queryKey: qk.coachPreferences, queryFn: getCoachPreferences })
  const providers = useQuery({ queryKey: qk.providers, queryFn: getAllProviders })
  const [draft, setDraft] = useState<Partial<CoachPreferences>>({})
  const [saving, setSaving] = useState(false)
  const [more, setMore] = useState(false)
  const desktop = isDesktopCoachNotificationAvailable()
  if (q.isLoading) return <Skeleton height={320} radius={12} />
  if (!q.data) return <Notice tone="danger">没能读取教练设置，请确认本地服务已启动。</Notice>
  const p: CoachPreferences = { ...q.data, ...draft }
  const level = p.proactivity_level ?? (p.proactive_enabled ? 'medium' : 'quiet')
  const ceiling = CAPS[level]
  const set = (patch: Partial<CoachPreferences>) => setDraft(d => ({ ...d, ...patch }))
  const hasAI = (providers.data ?? []).some(item => item.enabled && !!item.model && !!item.api_key_masked && !item.requires_key_confirmation)
  const zones = Array.from(new Set([deviceZone(), 'Asia/Shanghai', 'UTC', 'Asia/Tokyo', 'Europe/London', 'America/New_York', 'America/Los_Angeles']))
  const nextTime = q.data.next_window_at ? new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: p.time_zone }).format(parseServerTime(q.data.next_window_at)!) : '—'
  const save = async () => {
    setSaving(true)
    try {
      if (Object.keys(draft).length > 0) {
        const next = await updateCoachPreferences(draft)
        if (!next) throw new Error('教练设置保存失败')
      }
      localStorage.setItem('coach_preferences_updated', String(Date.now()))
      window.dispatchEvent(new StorageEvent('storage', { key: 'coach_preferences_updated' }))
      setDraft({})
      await qc.invalidateQueries({ queryKey: qk.coachPreferences })
      if ('time_zone' in draft || 'time_zone_auto' in draft) invalidateZoneQueries()
      toast.success('教练设置已保存')
    } catch (e) { toast.error(e instanceof Error ? e.message : '保存失败') }
    finally { setSaving(false) }
  }
  const toggleChannel = (value: string, on: boolean) => {
    const cur = new Set(p.allowed_channels ?? [])
    if (on) cur.add(value)
    else cur.delete(value)
    set({ allowed_channels: Array.from(cur) })
  }
  return <>
    <Group title="教练性格" desc="只改变说话方式，不会改变教学原则和评分。"><CoachPersonaSelector /></Group>
    <Group title="主动程度" desc="教练宁可少说一句，也不想变成另一个通知收件箱。">
      {!p.enabled && <Notice>教练已关闭，只在你提问时回应。</Notice>}
      <fieldset aria-label="主动程度" disabled={!p.enabled || saving} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
        <div className={s.stack}>
          <Segmented ariaLabel="主动程度" value={level} options={[{value:'quiet',label:'安静'},{value:'medium',label:'中等'},{value:'active',label:'积极'}]}
            onChange={v => set({proactivity_level:v, proactive_enabled:v !== 'quiet', max_nudges_per_day:CAPS[v]})} />
          <p style={{ margin: 0 }}>{level === 'quiet' ? tr('只保留晚上的复习提醒，教练不会主动找你。')
            : level === 'medium' ? tr('每天最多 3 条 · 中午 12:30、学习前、晚上 21:30')
            : tr('每天最多 5 条 · 9:00、12:30、16:00、学习前、21:30')}</p>
          {level !== 'quiet' && <>
            <p style={{ margin: 0 }}>{trf(q.data.study_window_default ? '学习前（默认 {0}）' : '学习前（约 {0}）', [q.data.study_window_time || '19:00'])}</p>
            <p style={{ margin: 0 }}>没有值得说的事时，一条都不会发。</p>
            <SwitchField label="用 AI 判断该不该提醒" checked={p.ai_judgement_enabled ?? true} disabled={!hasAI}
              description={hasAI ? trf('每天最多调用模型 {0} 次，费用记在你配置的 Key 上。', [level === 'active' ? 7 : 4]) : '还没有连接模型，目前只用固定规则。'}
              onCheckedChange={v => set({ai_judgement_enabled:v})} />
            <p style={{margin:0}}>关掉后只用固定规则和模板，不花钱。</p>
            {!hasAI && <Button variant="ghost" onClick={() => useShell.getState().openSettings('ai')}>去连接 AI 模型</Button>}
            <p role="status" style={{margin:0}}>{trf('今天已提醒 {0} / {1} 次 · 下次查看 {2}', [
              q.data.today_nudges_sent ?? 0, q.data.today_nudge_cap ?? (q.data.proactive_enabled ? 3 : 0), nextTime])}</p>
            {Object.keys(draft).some(key => ['proactivity_level','time_zone','max_nudges_per_day'].includes(key)) &&
              <p style={{margin:0}}>保存后更新次数上限和下次查看时间。</p>}
          </>}
        </div>
      </fieldset>
    </Group>
    <Group title="复习提醒"><Rows><div className={s.row}>
      <SwitchField label="每天晚上提醒我复习" description="还有到期复习时提醒，遵守免打扰时段。" checked={p.review_reminder_enabled} onCheckedChange={v => set({review_reminder_enabled:v})} />
      <Field label="提醒时间"><Input type="time" value={p.review_reminder_time || '20:00'} disabled={!p.review_reminder_enabled} onChange={e => set({review_reminder_time:e.target.value})} /></Field>
    </div></Rows></Group>
    <Group title="睡眠整理" desc="每天结束时整理真实学习记录。">
      <Rows><div className={s.row}><SwitchField label="睡眠整理" checked={p.sleep_consolidation_enabled ?? true}
        description={!(p.sleep_consolidation_enabled ?? true)
          ? '已关闭：晚上不整理，也不写手记。'
          : hasAI ? '每晚整理真实学习记录。只有另行授权开启模型功能时才会调用 AI；未开启时只生成模板手记。'
            : '当前没有配置模型：只写模板手记，不新增记忆。'}
        onCheckedChange={v => set({sleep_consolidation_enabled:v})} /></div></Rows>
      {!hasAI && <Button variant="ghost" size="sm" onClick={() => useShell.getState().openSettings('ai')}>去配置模型</Button>}
    </Group>
    <Group title="教练悬浮球" desc="页面角落那个会眨眼的小球。重要的提醒由它来说，点它可以随时提问。">
      <Rows><div className={s.row}><SwitchField label="显示教练悬浮球" description="可以拖到屏幕任意一边。关闭后，可在通知铃铛里查看学习提醒。" checked={orbEnabled} onCheckedChange={setOrbEnabled} /></div></Rows>
    </Group>
    <Button variant="ghost" aria-expanded={more} onClick={() => setMore(v => !v)}>更多设置</Button>
    {more && <Group title="更多设置"><Rows>
      <div className={s.row}><div className={s.stack} style={{flex:1}}>
        <SwitchField label="启用教练" description="关闭后教练只在你提问时回应，不会主动提醒。" checked={p.enabled} onCheckedChange={v => set({enabled:v})} />
        <SwitchField label="桌面通知" description={desktop ? '应用在后台时也能收到提醒。' : '仅在启问桌面版中可用。'}
          checked={p.desktop_notifications_enabled} disabled={!desktop || !p.enabled}
          onCheckedChange={v => set({desktop_notifications_enabled:v, ...(v ? {allowed_channels:Array.from(new Set([...(p.allowed_channels ?? []),'desktop_notification']))} : {})})} />
      </div></div>
      <Row label="提醒出现的位置"><div className={s.actions}>{CHANNELS.map(c => <Checkbox key={c.value} label={c.label} checked={(p.allowed_channels ?? []).includes(c.value)} disabled={c.value === 'desktop_notification' && !desktop} onCheckedChange={v => toggleChannel(c.value,v)} />)}</div></Row>
      <div className={s.row}><div className={s.grid2} style={{flex:1}}>
        <Field label="每天最多（不超过档位上限）"><Select ariaLabel="每天最多（不超过档位上限）" disabled={!ceiling}
          value={String(ceiling ? Math.min(p.max_nudges_per_day,ceiling) : 0)}
          options={Array.from({length:ceiling || 1},(_,i)=>({value:String(ceiling ? i+1 : 0),label:String(ceiling ? i+1 : 0)}))}
          onValueChange={v => set({max_nudges_per_day:Number(v)})} /></Field>
        <Field label="两次提醒至少间隔" htmlFor="c-gap"><Input id="c-gap" type="number" min={0} max={1440} value={p.min_minutes_between_nudges} onChange={e => set({min_minutes_between_nudges:Math.max(0,Math.min(1440,Number(e.target.value)||0))})} suffix="分钟" /></Field>
        <Field label="免打扰开始" htmlFor="c-qs"><Input id="c-qs" type="time" step={900} value={p.quiet_hours_start ?? ''} onChange={e => set({quiet_hours_start:e.target.value || null})} /></Field>
        <Field label="免打扰结束" htmlFor="c-qe"><Input id="c-qe" type="time" step={900} value={p.quiet_hours_end ?? ''} onChange={e => set({quiet_hours_end:e.target.value || null})} /></Field>
        <Field label="时区"><Select ariaLabel="时区" value={p.time_zone} onValueChange={v => set({time_zone:v,time_zone_auto:false})} options={zones.map(z=>({value:z,label:z === deviceZone() ? z+tr('（本机）') : z}))} />
          <SwitchField label="跟随浏览器时区" checked={p.time_zone_auto} onCheckedChange={v => set({time_zone_auto:v,...(v ? {time_zone:deviceZone()} : {})})} />
        </Field>
      </div></div>
    </Rows></Group>}
    <div className={s.actions} style={{marginTop:20}}><Button variant="primary" loading={saving} onClick={() => void save()}>保存教练设置</Button></div>
  </>
}
