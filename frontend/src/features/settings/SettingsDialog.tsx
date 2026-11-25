import { Suspense, lazy, type ReactNode } from 'react'
import * as RDialog from '@radix-ui/react-dialog'
import { Bell, Bot, Cpu, Link2, Palette, Quote, ScrollText, WandSparkles, ServerCog, UserRound, ShieldCheck, X } from 'lucide-react'
import { IconButton, Skeleton } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import { useShell, type SettingsSection } from '../../app/shell/shellStore'
import overlay from '../../ui/overlays.module.css'
import s from './settings.module.css'

const AppearanceSection = lazy(() => import('./sections/AppearanceSection').then(m => ({ default: m.AppearanceSection })))
const AISection = lazy(() => import('./sections/AISection').then(m => ({ default: m.AISection })))
const CoachSection = lazy(() => import('./sections/CoachSection').then(m => ({ default: m.CoachSection })))
const PromptsSection = lazy(() => import('./sections/PromptsSection').then(m => ({ default: m.PromptsSection })))
const SkillsSection = lazy(() => import('./sections/SkillsSection').then(m => ({ default: m.SkillsSection })))
const MotivationSection = lazy(() => import('./sections/MotivationSection').then(m => ({ default: m.MotivationSection })))
const SystemSection = lazy(() => import('./sections/SystemSection').then(m => ({ default: m.SystemSection })))
const AccountSection = lazy(() => import('./sections/AccountSection').then(m => ({ default: m.AccountSection })))
const AdminSection = lazy(() => import('./sections/AdminSection').then(m => ({ default: m.AdminSection })))
const ConnectionsSection = lazy(() => import('./sections/ConnectionsSection').then(m => ({ default: m.ConnectionsSection })))

const SECTIONS: Array<{ key: SettingsSection; label: string; icon: ReactNode; title: string; desc: string }> = [
  { key: 'account', label: '账号', icon: <UserRound />, title: '账号', desc: '登录信息、密码，以及你的数据。' },
  { key: 'appearance', label: '外观', icon: <Palette />, title: '外观', desc: '主题与背景。浅色适合白天，深色适合夜里长时间学习。' },
  { key: 'ai', label: 'AI 模型', icon: <Cpu />, title: 'AI 模型', desc: '连接模型服务，选择日常对话和学习任务使用的主用模型。' },
  { key: 'coach', label: '教练与提醒', icon: <Bell />, title: '教练与提醒', desc: '教练怎么说话、什么时候主动找你、多频繁。' },
  { key: 'prompts', label: '提示词', icon: <ScrollText />, title: '提示词', desc: '每种学习场景都有独立的提示词。自定义之后会优先使用你的版本。' },
  { key: 'skills', label: '聊天技能', icon: <WandSparkles />, title: 'Skill 管理', desc: '通过 / 指令选择内置或自定义工作流。自定义指令无法执行任意代码，也不能绕过写入确认。' },
  { key: 'motivation', label: '激励语录', icon: <Quote />, title: '激励语录', desc: '「今天」页面和专注页面展示的那一句话。' },
  { key: 'connections', label: '已连接应用', icon: <Link2 />, title: '已连接的应用', desc: 'ChatGPT 等应用经你授权后，可以读取学习数据、同步聊天。断开后对方立即失去访问。' },
  { key: 'admin', label: '用户管理', icon: <ShieldCheck />, title: '用户管理', desc: '这个站点的注册方式和用户。只有管理员能看到。' },
  { key: 'system', label: '系统与更新', icon: <ServerCog />, title: '系统与更新', desc: '版本、更新检查和通知。' },
]

export function SettingsDialog() {
  const open = useShell(st => st.settingsOpen)
  const section = useShell(st => st.settingsSection)
  const close = useShell(st => st.closeSettings)
  const arg = useShell(st => st.settingsArg)
  const isAdmin = useAuthStore(st => Boolean(st.user?.is_admin))
  const sections = SECTIONS.filter(x => x.key !== 'admin' || isAdmin)
  const go = (k: SettingsSection) => useShell.setState(state => ({ settingsSection: k, settingsArg: state.settingsSection === k ? state.settingsArg : null }))
  const current = sections.find(x => x.key === section) ?? sections[0]

  return (
    <RDialog.Root open={open} onOpenChange={v => !v && close()}>
      <RDialog.Portal>
        <RDialog.Overlay className={overlay.overlay} />
        <RDialog.Content className={s.dialog} data-section={current.key} aria-describedby={undefined}
          onCloseAutoFocus={event => {
            if (section !== 'ai' || arg !== 'issues') return
            const indicator = document.getElementById('ai-issue-indicator')
            if (indicator) {
              event.preventDefault()
              indicator.focus()
            }
          }}>
          <nav className={s.nav} role="tablist" aria-label="设置分区" aria-orientation="vertical">
            <RDialog.Title className={s.navTitle}>设置</RDialog.Title>
            {sections.map(x => (
              <button
                key={x.key}
                type="button"
                role="tab"
                aria-selected={x.key === current.key}
                className={s.navItem}
                onClick={() => go(x.key)}
              >
                {x.icon}
                {x.label}
              </button>
            ))}
            <p className={s.navFoot}>
              <Bot size={12} style={{ display: 'inline', verticalAlign: '-2px', marginRight: 4 }} aria-hidden />
              所有设置只作用于当前账号。
            </p>
          </nav>
          <section className={s.body} role="tabpanel" aria-label={current.title}>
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
                {current.key === 'coach' && <CoachSection />}
                {current.key === 'prompts' && <PromptsSection initialKey={arg ?? undefined} />}
                {current.key === 'skills' && <SkillsSection />}
                {current.key === 'motivation' && <MotivationSection />}
                {current.key === 'connections' && <ConnectionsSection />}
                {current.key === 'system' && <SystemSection />}
              </Suspense>
            </div>
          </section>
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
