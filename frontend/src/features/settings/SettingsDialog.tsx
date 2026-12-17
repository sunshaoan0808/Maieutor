import { Suspense, lazy, useCallback, useRef, useState, type ReactNode } from 'react'
import * as RDialog from '@radix-ui/react-dialog'
import { Bell, ChevronLeft, ChevronRight, Cpu, Gauge, Link2, Palette, Quote, ScrollText, WandSparkles, ServerCog, UserRound, ShieldCheck, X } from 'lucide-react'
import { Confirm, IconButton, Segmented, Skeleton } from '../../ui'
import { useThemeStore, type ThemeMode } from '../../stores/themeStore'
import { useAuthStore } from '../../stores/authStore'
import { tr, useLocaleStore } from '../../i18n'
import { useShell, type SettingsSection } from '../../app/shell/shellStore'
import overlay from '../../ui/overlays.module.css'
import s from './settings.module.css'

const AppearanceSection = lazy(() => import('./sections/AppearanceSection').then(m => ({ default: m.AppearanceSection })))
const AISection = lazy(() => import('./sections/AISection').then(m => ({ default: m.AISection })))
const BudgetSection = lazy(() => import('./sections/BudgetSection').then(m => ({ default: m.BudgetSection })))
const AiPermissionSection = lazy(() => import('./sections/AiPermissionPanel').then(m => ({ default: m.AiPermissionPanel })))
const CoachSection = lazy(() => import('./sections/CoachSection').then(m => ({ default: m.CoachSection })))
const PromptsSection = lazy(() => import('./sections/PromptsSection').then(m => ({ default: m.PromptsSection })))
const SkillsSection = lazy(() => import('./sections/SkillsSection').then(m => ({ default: m.SkillsSection })))
const MotivationSection = lazy(() => import('./sections/MotivationSection').then(m => ({ default: m.MotivationSection })))
const SystemSection = lazy(() => import('./sections/SystemSection').then(m => ({ default: m.SystemSection })))
const AccountSection = lazy(() => import('./sections/AccountSection').then(m => ({ default: m.AccountSection })))
const AdminSection = lazy(() => import('./sections/AdminSection').then(m => ({ default: m.AdminSection })))
const ConnectionsSection = lazy(() => import('./sections/ConnectionsSection').then(m => ({ default: m.ConnectionsSection })))

const SECTIONS: Array<{ key: SettingsSection; label: string; icon: ReactNode; title: string; desc: string }> = [
  { key: 'account', get label() { return tr('账号') }, icon: <UserRound />, get title() { return tr('账号') }, get desc() { return tr('登录信息、密码，以及你的数据。') } },
  { key: 'appearance', get label() { return tr('外观') }, icon: <Palette />, get title() { return tr('外观') }, get desc() { return tr('主题与背景。浅色适合白天，深色适合夜里长时间学习。') } },
  { key: 'ai', get label() { return tr('AI 模型') }, icon: <Cpu />, get title() { return tr('AI 模型') }, get desc() { return tr('连接模型服务，选择日常对话和学习任务使用的主用模型。') } },
  { key: 'budget', get label() { return tr('AI 预算') }, icon: <Gauge />, get title() { return tr('AI 预算') }, get desc() { return tr('全 App 每月 Token 额度，超预算提醒并由你确认是否继续。') } },
  { key: 'ai-permission', get label() { return tr('AI 权限') }, icon: <ShieldCheck />, get title() { return tr('AI 权限') }, get desc() { return tr('决定 AI 能否修改你的学习数据，并处理 AI 发起的待确认动作。') } },
  { key: 'coach', get label() { return tr('教练与提醒') }, icon: <Bell />, get title() { return tr('教练与提醒') }, get desc() { return tr('教练怎么说话、什么时候主动找你、多频繁。') } },
  { key: 'prompts', get label() { return tr('提示词') }, icon: <ScrollText />, get title() { return tr('提示词') }, get desc() { return tr('每种学习场景都有独立的提示词。自定义之后会优先使用你的版本。') } },
  { key: 'skills', get label() { return tr('聊天技能') }, icon: <WandSparkles />, get title() { return tr('Skill 管理') }, get desc() { return tr('通过 / 指令选择内置或自定义工作流。自定义指令无法执行任意代码，也不能绕过写入确认。') } },
  { key: 'motivation', get label() { return tr('激励语录') }, icon: <Quote />, get title() { return tr('激励语录') }, get desc() { return tr('「今天」页面和专注页面展示的那一句话。') } },
  { key: 'connections', get label() { return tr('已连接应用') }, icon: <Link2 />, get title() { return tr('已连接的应用') }, get desc() { return tr('ChatGPT 等应用经你授权后，可以读取学习数据、同步聊天。断开后对方立即失去访问。') } },
  { key: 'admin', get label() { return tr('用户管理') }, icon: <ShieldCheck />, get title() { return tr('用户管理') }, get desc() { return tr('这个站点的注册方式和用户。只有管理员能看到。') } },
  { key: 'system', get label() { return tr('系统与更新') }, icon: <ServerCog />, get title() { return tr('系统与更新') }, get desc() { return tr('版本、更新检查和通知。') } },
]

export function SettingsDialog() {
  useLocaleStore(st => st.locale)
  const open = useShell(st => st.settingsOpen)
  const section = useShell(st => st.settingsSection)
  const close = useShell(st => st.closeSettings)
  const arg = useShell(st => st.settingsArg)
  const isAdmin = useAuthStore(st => Boolean(st.user?.is_admin))
  const sections = SECTIONS.filter(x => x.key !== 'admin' || isAdmin)
  const dirty = useRef(false)
  const registerDirty = useCallback((value: boolean) => { dirty.current = value }, [])
  const [pendingLeave, setPendingLeave] = useState<(() => void) | null>(null)
  const leave = (work: () => void) => {
    if (dirty.current) setPendingLeave(() => work)
    else work()
  }
  const go = (k: SettingsSection) => leave(() => useShell.setState(state => ({ settingsSection: k, settingsArg: state.settingsSection === k ? state.settingsArg : null })))
  const isHome = section === 'home'
  const { mode, setMode } = useThemeStore()
  const current = sections.find(x => x.key === section) ?? sections[0]

  return (
    <RDialog.Root open={open} onOpenChange={v => !v && leave(close)}>
      <RDialog.Portal>
        <RDialog.Overlay className={overlay.overlay} />
        <RDialog.Content className={s.dialog} data-mx-glass="1" data-section={isHome ? 'home' : current.key}
          data-layout={['ai', 'prompts', 'skills', 'connections'].includes(current.key) && !isHome ? 'wide' : 'compact'} aria-describedby={undefined}
          onCloseAutoFocus={event => {
            if (section !== 'ai' || arg !== 'issues') return
            const indicator = document.getElementById('ai-issue-indicator')
            if (indicator) {
              event.preventDefault()
              indicator.focus()
            }
          }}>
          <span className={s.glassGrip} aria-hidden />
          <header className={s.glassHead}>
            {!isHome && <button type="button" className={s.glassBack} onClick={() => go('home')} aria-label="返回设置"><ChevronLeft /><span>设置</span></button>}
            <RDialog.Title className={s.glassTitle}>{isHome ? '设置' : current.title}</RDialog.Title>
            <RDialog.Close asChild><IconButton label="关闭设置" size="sm" noTooltip><X /></IconButton></RDialog.Close>
          </header>
          <section className={s.body} aria-label={isHome ? '设置主菜单' : current.title}>
            {isHome ? (
              <div className={s.glassHome}>
                <div className={s.glassGroup}>
                  <h3>外观</h3>
                  <div className={s.glassGroupBody}>
                    <div className={s.glassRow}><Palette aria-hidden /><span className={s.glassRowText}><strong>主题模式</strong><small>浅色纸面、深色夜读或跟随系统</small></span><Segmented<ThemeMode> size="sm" ariaLabel="主题模式" value={mode} onChange={v => setMode(v, { animate: true })} options={[{ value: 'warm', label: '浅色' }, { value: 'dark', label: '深色' }, { value: 'system', label: '自动' }]} /></div>
                    {sections.filter(x => x.key === 'appearance').map(x => <button type="button" key={x.key} className={s.glassRow} onClick={() => go(x.key)}>{x.icon}<span className={s.glassRowText}><strong>主题预览与背景图</strong><small>自定义工作区背景与透明度</small></span><ChevronRight aria-hidden /></button>)}
                  </div>
                </div>
                {[{ title: '学习与智能', keys: ['ai', 'ai-permission', 'coach', 'prompts', 'skills', 'motivation'] }, { title: '账号与系统', keys: ['account', 'connections', 'admin', 'system'] }].map(group => (
                  <div className={s.glassGroup} key={group.title}><h3>{group.title}</h3><div className={s.glassGroupBody}>{sections.filter(x => group.keys.includes(x.key)).map(x => <button type="button" className={s.glassRow} key={x.key} onClick={() => go(x.key)}>{x.icon}<span className={s.glassRowText}><strong>{x.label}</strong><small>{x.desc}</small></span><ChevronRight aria-hidden /></button>)}</div></div>
                ))}
                <p className={s.glassFoot}>所有设置只作用于当前账号。</p>
              </div>
            ) : <>
            <div className={s.bodyHead}>
              <div className={s.bodyHeadText}>
                <h2 className={s.bodyTitle}>{current.title}</h2>
                <p className={s.bodyDesc}>{current.desc}</p>
              </div>
              <RDialog.Close asChild>
                <IconButton label="关闭设置" size="sm" noTooltip>
                  <X />
                </IconButton>
              </RDialog.Close>
            </div>
            <div className={s.bodyScroll}>
              <Suspense
                fallback={
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    <Skeleton height={52} radius={12} />
                    <Skeleton height={52} radius={12} />
                    <Skeleton height={120} radius={12} />
                  </div>
                }
              >
                {current.key === 'account' && <AccountSection />}
                {current.key === 'admin' && isAdmin && <AdminSection />}
                {current.key === 'appearance' && <AppearanceSection />}
                {current.key === 'ai' && <AISection focusIssues={arg === 'issues'} />}
                {current.key === 'budget' && <BudgetSection />}
                {current.key === 'ai-permission' && <AiPermissionSection />}
                {current.key === 'coach' && <CoachSection />}
                {current.key === 'prompts' && <PromptsSection initialKey={arg ?? undefined} onDirtyChange={registerDirty} />}
                {current.key === 'skills' && <SkillsSection />}
                {current.key === 'motivation' && <MotivationSection />}
                {current.key === 'connections' && <ConnectionsSection />}
                {current.key === 'system' && <SystemSection />}
              </Suspense>
            </div>
            </>}
          </section>
          <Confirm open={pendingLeave !== null} onOpenChange={v => !v && setPendingLeave(null)}
            title="放弃未保存的修改？" description="离开提示词设置会丢掉当前编辑的内容。"
            confirmLabel="放弃并离开" onConfirm={() => {
              dirty.current = false
              pendingLeave?.()
              setPendingLeave(null)
            }} />
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  )
}

/* ---------------- shared layout helpers for sections ---------------- */
export function Group({ title, desc, children }: { title?: ReactNode; desc?: ReactNode; children: ReactNode }) {
  return (
    <div className={s.group}>
      {title && <h3 className={s.groupTitle}>{title}</h3>}
      {desc && <p className={s.groupDesc}>{desc}</p>}
      {children}
    </div>
  )
}

export function Rows({ children }: { children: ReactNode }) {
  return <div className={s.rows}>{children}</div>
}

export function Row({ label, hint, children, htmlFor }: { label: ReactNode; hint?: ReactNode; children?: ReactNode; htmlFor?: string }) {
  return (
    <div className={s.row}>
      <div className={s.rowText}>
        <label className={s.rowLabel} htmlFor={htmlFor}>
          {label}
        </label>
        {hint && <span className={s.rowHint}>{hint}</span>}
      </div>
      {children && <div className={s.rowControl}>{children}</div>}
    </div>
  )
}

export const settingsStyles = s
