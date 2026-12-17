import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import * as RDialog from '@radix-ui/react-dialog'
import {
  Bell,
  ChevronLeft,
  Cpu,
  Link2,
  Palette,
  Quote,
  ScrollText,
  Search,
  ServerCog,
  ShieldCheck,
  UserRound,
  WandSparkles,
  X,
} from 'lucide-react'
import { Button, Confirm, IconButton, Skeleton } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import { tr, useLocaleStore } from '../../i18n'
import { useShell, type SettingsSection } from '../../app/shell/shellStore'
import overlay from '../../ui/overlays.module.css'
import { SettingsDirtyContext, type SectionDirtyRegistration } from './useSettingsDirty'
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

interface SectionMeta {
  key: SettingsSection
  group: 'study' | 'ai' | 'account' | 'site'
  keywords: string
  readonly label: string
  icon: ReactNode
  readonly title: string
  readonly desc: string
}

const SECTIONS: SectionMeta[] = [
  { key: 'appearance', group: 'study', keywords: '主题 浅色 深色 背景 透明度 导航 外观 theme dark light', get label() { return tr('外观') }, icon: <Palette />, get title() { return tr('外观') }, get desc() { return tr('主题、背景图与导航显示') } },
  { key: 'coach', group: 'study', keywords: '教练 提醒 免打扰 时区 人格 伙伴 复习 reminder persona', get label() { return tr('教练与提醒') }, icon: <Bell />, get title() { return tr('教练与提醒') }, get desc() { return tr('教练性格、提醒节奏与伙伴外观') } },
  { key: 'motivation', group: 'study', keywords: '激励 语录 名言 轮换 quote', get label() { return tr('激励语录') }, icon: <Quote />, get title() { return tr('激励语录') }, get desc() { return tr('今天与专注页的励志语录') } },
  { key: 'ai', group: 'ai', keywords: '模型 ai api key 连接 扫描识别 ocr 联网 检索 model provider', get label() { return tr('AI 模型') }, icon: <Cpu />, get title() { return tr('AI 模型') }, get desc() { return tr('模型连接、默认模型与联网检索') } },
  { key: 'prompts', group: 'ai', keywords: '提示词 prompt 场景 模板', get label() { return tr('提示词') }, icon: <ScrollText />, get title() { return tr('提示词') }, get desc() { return tr('自定义各学习场景的教学提示词') } },
  { key: 'skills', group: 'ai', keywords: '技能 skill 指令 斜杠 workflow', get label() { return tr('聊天技能') }, icon: <WandSparkles />, get title() { return tr('Skill 管理') }, get desc() { return tr('管理 / 快捷指令与工作流') } },
  { key: 'account', group: 'account', keywords: '账号 邮箱 密码 导出 注销 account export password', get label() { return tr('账号') }, icon: <UserRound />, get title() { return tr('账号') }, get desc() { return tr('邮箱、密码与数据导出') } },
  { key: 'connections', group: 'account', keywords: '已连接 应用 授权 令牌 mcp chatgpt token', get label() { return tr('已连接应用') }, icon: <Link2 />, get title() { return tr('已连接的应用') }, get desc() { return tr('管理已授权应用与 MCP 连接令牌') } },
  { key: 'system', group: 'account', keywords: '系统 更新 版本 通知 桌面 update version', get label() { return tr('系统与更新') }, icon: <ServerCog />, get title() { return tr('系统与更新') }, get desc() { return tr('版本信息与更新检查') } },
  { key: 'admin', group: 'site', keywords: '管理员 用户 邀请 注册 邮件 admin invite', get label() { return tr('用户管理') }, icon: <ShieldCheck />, get title() { return tr('用户管理') }, get desc() { return tr('站点注册策略与成员管理') } },
]

const GROUP_LABELS: Array<{ key: SectionMeta['group']; title: () => string }> = [
  { key: 'study', title: () => tr('学习体验') },
  { key: 'ai', title: () => tr('AI 与输入') },
  { key: 'account', title: () => tr('账号与系统') },
  { key: 'site', title: () => tr('站点') },
]

export function SettingsDialog() {
  useLocaleStore(st => st.locale)
  const open = useShell(st => st.settingsOpen)
  const section = useShell(st => st.settingsSection)
  const close = useShell(st => st.closeSettings)
  const arg = useShell(st => st.settingsArg)
  const isAdmin = useAuthStore(st => Boolean(st.user?.is_admin))
  const sections = useMemo(() => SECTIONS.filter(x => x.key !== 'admin' || isAdmin), [isAdmin])

  const dirty = useRef(false)
  const [dirtyReg, setDirtyReg] = useState<SectionDirtyRegistration | null>(null)
  const [nudged, setNudged] = useState(false)
  const nudgeTimer = useRef<number | null>(null)
  const [query, setQuery] = useState('')
  const [mobileNavView, setMobileNavView] = useState(false)
  const [stageDir, setStageDir] = useState<'down' | 'up'>('down')
  const prevSectionRef = useRef<SettingsSection>(section)
  const bodyScrollRef = useRef<HTMLDivElement | null>(null)

  const registerDirty = useCallback((value: boolean) => {
    dirty.current = value
  }, [])
  const registerSectionDirty = useCallback((reg: SectionDirtyRegistration | null) => {
    setDirtyReg(reg)
    dirty.current = Boolean(reg && reg.dirtyCount > 0)
  }, [])

  const [pendingLeave, setPendingLeave] = useState<(() => void) | null>(null)

  const triggerNudge = useCallback(() => {
    setNudged(true)
    if (nudgeTimer.current !== null) window.clearTimeout(nudgeTimer.current)
    nudgeTimer.current = window.setTimeout(() => {
      nudgeTimer.current = null
      setNudged(false)
    }, 360)
  }, [])

  const leave = useCallback((work: () => void) => {
    if (dirty.current || (dirtyReg && dirtyReg.dirtyCount > 0)) {
      if (dirtyReg && dirtyReg.onSave) triggerNudge()
      setPendingLeave(() => work)
    } else {
      work()
    }
  }, [dirtyReg, triggerNudge])

  useEffect(() => () => {
    if (nudgeTimer.current !== null) window.clearTimeout(nudgeTimer.current)
  }, [])

  // Compute subtle directional stage transitions when switching sections.
  useEffect(() => {
    const prev = prevSectionRef.current
    if (prev === section) return
    const prevIdx = sections.findIndex(x => x.key === prev)
    const nextIdx = sections.findIndex(x => x.key === section)
    setStageDir(nextIdx >= prevIdx ? 'down' : 'up')
    prevSectionRef.current = section
    if (bodyScrollRef.current) bodyScrollRef.current.scrollTop = 0
  }, [section, sections])

  useEffect(() => {
    if (open) setMobileNavView(false)
  }, [open, section])

  // Support Cmd/Ctrl+S inside settings when a dirty section provides onSave.
  useEffect(() => {
    if (!open || !dirtyReg?.onSave || dirtyReg.dirtyCount <= 0) return
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
        event.preventDefault()
        void dirtyReg.onSave?.()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, dirtyReg])

  const go = useCallback(
    (k: SettingsSection) => {
      if (k === section) {
        setMobileNavView(false)
        return
      }
      leave(() => {
        setMobileNavView(false)
        useShell.setState(state => ({
          settingsSection: k,
          settingsArg: state.settingsSection === k ? state.settingsArg : null,
        }))
      })
    },
    [leave, section],
  )

  const current = sections.find(x => x.key === section) ?? sections[0]
  const normalizedQuery = query.trim().toLowerCase()
  const filteredSections = useMemo(() => {
    if (!normalizedQuery) return sections
    return sections.filter(item =>
      `${item.label} ${item.title} ${item.desc} ${item.keywords}`.toLowerCase().includes(normalizedQuery),
    )
  }, [normalizedQuery, sections])

  const dirtyContextValue = useMemo(() => ({ register: registerSectionDirty }), [registerSectionDirty])
  const showDirtyBar = Boolean(dirtyReg && dirtyReg.dirtyCount > 0)

  return (
    <RDialog.Root open={open} onOpenChange={v => !v && leave(close)}>
      <RDialog.Portal>
        <RDialog.Overlay className={overlay.overlay} />
        <RDialog.Content
          className={s.dialog}
          data-mx-glass="1"
          data-layout={section === 'ai' || section === 'prompts' || section === 'skills' || section === 'connections' ? 'wide' : 'compact'}
          data-section={current.key}
          data-view={mobileNavView ? 'home' : 'detail'}
          aria-describedby={undefined}
          onCloseAutoFocus={event => {
            if (section !== 'ai' || arg !== 'issues') return
            const indicator = document.getElementById('ai-issue-indicator')
            if (indicator) {
              event.preventDefault()
              indicator.focus()
            }
          }}
        >
          <span className={s.glassGrip} aria-hidden />

          {/* Left fixed 208px directory on desktop; doubles as full home sheet on narrow viewports */}
          <aside className={s.nav} aria-label={tr('设置目录')}>
            <div className={s.navHead}>
              <h2 className={s.navTitle}>{tr('设置')}</h2>
              <div className={s.navMobileClose}>
                <RDialog.Close asChild>
                  <IconButton label={tr('关闭设置')} size="sm" noTooltip>
                    <X />
                  </IconButton>
                </RDialog.Close>
              </div>
            </div>

            <div className={s.navSearch}>
              <Search size={13} aria-hidden />
              <input
                type="search"
                value={query}
                onChange={e => setQuery(e.target.value)}
                placeholder={tr('搜索设置…')}
                aria-label={tr('搜索设置')}
              />
            </div>

            <div className={s.navList} role="tablist" aria-orientation="vertical">
              {GROUP_LABELS.map(group => {
                const groupItems = filteredSections.filter(x => x.group === group.key)
                if (groupItems.length === 0) return null
                return (
                  <div className={s.navGroup} key={group.key}>
                    <span className={s.navGroupLabel}>{group.title()}</span>
                    {groupItems.map(item => (
                      <button
                        type="button"
                        role="tab"
                        key={item.key}
                        aria-selected={current.key === item.key}
                        className={s.navItem}
                        onClick={() => go(item.key)}
                      >
                        {item.icon}
                        <span>{item.label}</span>
                      </button>
                    ))}
                  </div>
                )
              })}

              {filteredSections.length === 0 && (
                <p className={s.navEmpty}>{tr('未找到匹配的设置项')}</p>
              )}
            </div>
          </aside>

          {/* Right content surface */}
          <section
            className={s.body}
            data-dirty={showDirtyBar || undefined}
            aria-label={current.title}
          >
            <header className={s.glassHead}>
              <button
                type="button"
                className={s.glassBack}
                onClick={() => leave(() => setMobileNavView(true))}
                aria-label={tr('返回设置')}
              >
                <ChevronLeft />
                <span>{tr('设置')}</span>
              </button>
              <div className={s.headTitleGroup}>
                <RDialog.Title className={s.glassTitle}>{current.title}</RDialog.Title>
              </div>
              <RDialog.Close asChild>
                <IconButton label={tr('关闭设置')} size="sm" noTooltip>
                  <X />
                </IconButton>
              </RDialog.Close>
            </header>

            <SettingsDirtyContext.Provider value={dirtyContextValue}>
              <div ref={bodyScrollRef} className={s.bodyScroll}>
                <div key={current.key} className={s.sectionStage} data-dir={stageDir}>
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
                    {current.key === 'prompts' && <PromptsSection initialKey={arg ?? undefined} onDirtyChange={registerDirty} />}
                    {current.key === 'skills' && <SkillsSection />}
                    {current.key === 'motivation' && <MotivationSection />}
                    {current.key === 'connections' && <ConnectionsSection />}
                    {current.key === 'system' && <SystemSection />}
                  </Suspense>
                </div>
              </div>
            </SettingsDirtyContext.Provider>

            {/* Right-pane Sticky Slide-up Dirty Bar (never overlaps left directory) */}
            <div className={s.dirtyBarWrap} aria-live="polite">
              <div className={s.dirtyBar} data-visible={showDirtyBar || undefined} data-nudged={nudged || undefined}>
                <span className={s.dirtyBarText}>
                  {dirtyReg?.error
                    ? dirtyReg.error
                    : tr(`${dirtyReg?.dirtyCount ?? 0} 项修改尚未保存`)}
                </span>
                <div className={s.dirtyBarActions}>
                  {dirtyReg?.onReset && (
                    <Button size="sm" variant="ghost" disabled={dirtyReg.saving} onClick={dirtyReg.onReset}>
                      {tr('撤销')}
                    </Button>
                  )}
                  {dirtyReg?.onSave && (
                    <Button size="sm" variant="primary" loading={dirtyReg.saving} onClick={() => void dirtyReg.onSave?.()}>
                      {tr('保存本区')}
                    </Button>
                  )}
                </div>
              </div>
            </div>
          </section>

          <Confirm
            open={pendingLeave !== null}
            onOpenChange={v => !v && setPendingLeave(null)}
            title={tr('放弃未保存的修改？')}
            description={tr('离开当前设置分区会丢掉尚未保存的编辑内容。')}
            confirmLabel={tr('放弃并离开')}
            onConfirm={() => {
              dirty.current = false
              dirtyReg?.onReset?.()
              setDirtyReg(null)
              pendingLeave?.()
              setPendingLeave(null)
            }}
          />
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
