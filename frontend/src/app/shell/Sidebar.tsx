import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import * as RDialog from '@radix-ui/react-dialog'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ChevronDown, Command, Compass, Download, Languages, LogOut, Moon, PanelLeft, RefreshCw, Rocket, RotateCw, Search, Settings, Sun, TriangleAlert, UserRound, X } from 'lucide-react'
import { IconButton, Kbd, ProgressRing, Tooltip } from '../../ui/controls'
import { toast } from '../../ui'
import { Menu } from '../../ui/overlays'
import { Wordmark } from '../../ui/brand'
import { useAuthStore } from '../../stores/authStore'
import { usePomodoroStore } from '../../stores/pomodoroStore'
import { useSyncStatus } from '../../sync/useSyncStatus'
import { requestSyncAll } from '../../sync/syncBridge'
import { getDueReviewCount } from '../../services/reviewApi'
import { listAgentMemoryCandidates } from '../../services/agentApi'
import { HUB_NAV, MORE_NAV, PRIMARY_NAV, isEntryActive, type NavEntry } from '../nav'
import { getDailyStats } from '../../services/pomodoroApi'
import { accountAgeDays, APP_UPDATE_INFO_EVENT } from './globalBehaviours'
import type { SystemUpdateInfo } from '../../services/systemApi'
import {
  checkForDesktopUpdate,
  downloadDesktopUpdate,
  getDesktopUpdateState,
  isDesktopUpdaterAvailable,
  quitAndInstallDesktopUpdate,
  subscribeDesktopUpdateState,
  type DesktopUpdateState,
} from '../../services/desktopUpdater'
import { getDisplayedLatestVersion, hasDownloadableUpdate } from '../../services/updateDisplay'
import { getApiErrorMessage } from '../../services/apiClient'
import { qk } from '../queryClient'
import { useShell } from './shellStore'
import s from './shell.module.css'
import { ChatSidebarSection } from './ChatSidebarSection'
import { useThemeStore } from '../../stores/themeStore'
import { tr, trf, useLocaleStore } from '../../i18n'

function formatClock(seconds: number) {
  const m = Math.floor(seconds / 60)
  const sec = Math.floor(seconds % 60)
  return `${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
}

function useNavBadges(enabled: boolean, createdAt: string | undefined) {
  const review = useQuery({ queryKey: qk.reviewDue, queryFn: getDueReviewCount, enabled, refetchInterval: 5 * 60_000 })
  const memory = useQuery({ queryKey: qk.memoryCandidates, queryFn: listAgentMemoryCandidates, enabled, staleTime: 60_000 })
  const week = useQuery({ queryKey: qk.pomodoroDaily(7), queryFn: () => getDailyStats(7), enabled, staleTime: 60_000 })
  const reviewDue = review.data ?? 0
  const memories = memory.data ?? []
  // Insights stay out of a newcomer's way until there is something to look at.
  const hasData = reviewDue > 0 || memories.length > 0
    || (week.data ?? []).some(day => (day.total_minutes ?? 0) > 0)
    || (accountAgeDays(createdAt) ?? 0) >= 7
  return {
    reviewDue,
    memoryPending: memories.filter(c => (c.review_status ?? c.status) === 'staged').length,
    hasData,
  }
}

export function Sidebar({ ready, inert, mobile = false }: { ready: boolean; inert?: boolean; mobile?: boolean }) {
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const user = useAuthStore(st => st.user)
  const logout = useAuthStore(st => st.logout)
  const desktopCollapsed = useShell(st => st.sidebarCollapsed)
  const collapsed = !mobile && desktopCollapsed
  const dark = useThemeStore(st => st.resolvedTheme === 'dark')
  const toggleTheme = useThemeStore(st => st.toggle)
  const locale = useLocaleStore(st => st.locale)
  const toggleLocale = useLocaleStore(st => st.toggleLocale)
  const { conflictCount } = useSyncStatus()
  const coachChatOpen = useShell(st => st.coachChatOpen)
  const coachChatPinned = useShell(st => st.coachChatPinned)
  const {
    toggleSidebar,
    setCoachChatOpen,
    setCommandOpen,
    setMobileNav,
    openSettings,
    openOnboardingTour,
    openOnboardingQuickstart,
    setConflictsOpen,
  } = useShell()
  const badges = useNavBadges(ready, user?.created_at)

  // Floating spring-gliding active pill inside the scrollable nav container.
  // Glides with physics spring on route change; locks tightly with zero lag on accordion resize.
  const navScrollRef = useRef<HTMLElement | null>(null)
  const primaryGroupRef = useRef<HTMLDivElement | null>(null)
  const itemRefs = useRef<Map<string, HTMLButtonElement>>(new Map())
  const lastActiveKeyRef = useRef<string | null>(null)
  const [pillRect, setPillRect] = useState<{
    top: number
    height: number
    ready: boolean
    animate: boolean
  }>({
    top: 0,
    height: 0,
    ready: false,
    animate: false,
  })
  const [navScrollEdge, setNavScrollEdge] = useState<{ top: boolean; bottom: boolean }>({ top: false, bottom: false })

  const visibleHubs = HUB_NAV.filter(hub => !hub.needsData || badges.hasData || isEntryActive(pathname, hub))
  const mainEntries = PRIMARY_NAV.filter(entry => !entry.tabs || visibleHubs.includes(entry))
  const activeKey =
    [...mainEntries, ...MORE_NAV].find(entry => isEntryActive(pathname, entry))?.key ?? null
  // Unpersisted default stays collapsed outside coach routes so Goal-first screens stay uncluttered.
  const coachChatVisible = coachChatPinned ? coachChatOpen : (coachChatOpen || activeKey === 'coach')

  const syncPill = useCallback((allowSpring: boolean) => {
    const container = navScrollRef.current
    const activeEl = activeKey ? itemRefs.current.get(activeKey) : null
    if (!container || !activeEl) {
      setPillRect(prev => (prev.ready ? { ...prev, ready: false } : prev))
      return
    }
    const cRect = container.getBoundingClientRect()
    const eRect = activeEl.getBoundingClientRect()
    const top = Math.round((eRect.top - cRect.top + container.scrollTop) * 2) / 2
    const height = Math.round(eRect.height * 2) / 2
    if (height <= 0) return
    setPillRect(prev => {
      const animate = allowSpring && prev.ready
      if (prev.ready && prev.top === top && prev.height === height && prev.animate === animate) return prev
      return { top, height, ready: true, animate }
    })
  }, [activeKey])

  const syncPillTrack = useCallback(() => {
    syncPill(false)
  }, [syncPill])

  const syncScrollEdges = useCallback(() => {
    const el = navScrollRef.current
    if (!el) return
    const top = el.scrollTop > 4
    const bottom = el.scrollHeight - el.scrollTop - el.clientHeight > 6
    setNavScrollEdge(prev => (prev.top === top && prev.bottom === bottom ? prev : { top, bottom }))
  }, [])

  useLayoutEffect(() => {
    const routeChanged = lastActiveKeyRef.current !== null && lastActiveKeyRef.current !== activeKey
    lastActiveKeyRef.current = activeKey
    syncPill(routeChanged)
    syncScrollEdges()
    const container = navScrollRef.current
    const primaryGroup = primaryGroupRef.current
    if (!container || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => {
      syncPill(false)
      syncScrollEdges()
    })
    ro.observe(container)
    if (primaryGroup) ro.observe(primaryGroup)
    return () => ro.disconnect()
  }, [activeKey, syncPill, syncScrollEdges, collapsed, coachChatVisible, visibleHubs.length, locale])

  const go = (path: string) => {
    navigate(path)
    setMobileNav(false)
  }

  const item = (n: NavEntry) => {
    const active = isEntryActive(pathname, n)
    const count = n.badgeKey ? badges[n.badgeKey] : 0
    const isCoach = n.key === 'coach'
    const row = (
      <div className={s.navItemWrap}>
        <button
          ref={node => {
            if (node) itemRefs.current.set(n.key, node)
            else itemRefs.current.delete(n.key)
          }}
          type="button"
          className={s.navItem}
          aria-current={active ? 'page' : undefined}
          data-badge={count > 0 || undefined}
          data-nav-key={n.key}
          data-has-toggle={isCoach && !collapsed ? 'true' : undefined}
          onClick={() => {
            if (isCoach && !collapsed && active) {
              setCoachChatOpen(!coachChatVisible)
              return
            }
            go(n.path)
          }}
        >
          <span className={s.navIcon} aria-hidden="true">
            {n.icon}
          </span>
          <span className={s.navText}>{n.label}</span>
          {count > 0 && (
            <span
              className={s.navBadge}
              data-tone={n.badgeKey === 'reviewDue' ? 'evidence' : n.badgeKey === 'memoryPending' ? 'ink' : undefined}
            >
              {count > 99 ? '99+' : count}
            </span>
          )}
        </button>
        {isCoach && !collapsed && (
          <button
            type="button"
            className={s.navExpandBtn}
            aria-label={coachChatVisible ? '收起对话管理' : '展开对话管理'}
            title={coachChatVisible ? '收起对话管理' : '展开对话管理'}
            aria-expanded={coachChatVisible}
            onClick={() => setCoachChatOpen(!coachChatVisible)}
          >
            <ChevronDown className={s.navExpandChevron} data-open={coachChatVisible || undefined} aria-hidden="true" />
          </button>
        )}
      </div>
    )
    return (
      <Tooltip key={n.key} label={n.label} side="right" disabled={!collapsed}>
        {row}
      </Tooltip>
    )
  }

  const entryRow = (n: NavEntry) => (
    <Fragment key={n.key}>
      {item(n)}
      {n.key === 'coach' && (
        <div
          className={s.chatSectionCollapse}
          data-open={coachChatVisible ? 'true' : 'false'}
          aria-hidden={!coachChatVisible || undefined}
          ref={node => {
            if (node) (node as HTMLElement & { inert: boolean }).inert = !coachChatVisible
          }}
          onTransitionEnd={syncPillTrack}
        >
          <div className={s.chatSectionCollapseInner}>
            <ChatSidebarSection ready={ready} pathname={pathname} onGo={go} onLayoutChange={syncPillTrack} />
          </div>
        </div>
      )}
    </Fragment>
  )

  const content = (
    <aside
      className={s.sidebar}
      aria-label="主导航"
      aria-hidden={inert || undefined}
      ref={node => {
        if (node) (node as HTMLElement & { inert: boolean }).inert = Boolean(inert)
      }}
    >
      <div className={s.brandRow}>
        {mobile && <RDialog.Title className="mx-visually-hidden">主导航</RDialog.Title>}
        <button type="button" className={s.brandLink} onClick={() => go('/today')} aria-label="启问首页">
          <Wordmark compact={collapsed} tile={28} variant="sidebar" />
        </button>
        <span className={`${s.brandToggle} ${s.desktopOnly}`}>
          <IconButton label="收起侧栏" kbd={['Ctrl', '\\']} size="sm" onClick={toggleSidebar}>
            <PanelLeft />
          </IconButton>
        </span>
        {mobile && (
          <RDialog.Close asChild>
            <IconButton label="关闭导航" noTooltip><X /></IconButton>
          </RDialog.Close>
        )}
      </div>

      <button type="button" className={s.search} onClick={() => setCommandOpen(true)} aria-label="搜索或跳转">
        <Search />
        <span className={s.searchText}>搜索或跳转…</span>
        <span className={s.searchKeys}>
          <Kbd>
            <Command size={10} />
          </Kbd>
          <Kbd>K</Kbd>
        </span>
      </button>

      <nav
        ref={navScrollRef}
        className={s.navScroll}
        aria-label="页面"
        data-scroll-top={navScrollEdge.top || undefined}
        data-scroll-bottom={navScrollEdge.bottom || undefined}
        onScroll={syncScrollEdges}
      >
        {pillRect.ready && (
          <span
            aria-hidden="true"
            className={s.navActivePill}
            data-animate={pillRect.animate || undefined}
            style={{
              transform: `translate3d(0, ${pillRect.top}px, 0)`,
              height: `${pillRect.height}px`,
            }}
          />
        )}
        <div ref={primaryGroupRef} className={s.navGroup}>
          {mainEntries.map(entryRow)}
        </div>
        <div className={s.navDivider} aria-hidden="true" />
        <div className={s.navGroup}>
          {!collapsed && <div className={s.navLabel}>{tr('更多')}</div>}
          {MORE_NAV.map(entryRow)}
        </div>
      </nav>

      <FocusDock onOpen={() => go('/pomodoro')} />
      <ConflictButton />
      <SidebarUpdateButton authenticated={Boolean(user)} />

      <div className={s.account}>
        <Menu
          side="top"
          align="start"
          minWidth={220}
          trigger={
            <button type="button" className={s.accountButton} aria-label="账户和设置">
              <span className={s.avatar}>{(user?.username ?? '?').slice(0, 1).toUpperCase()}</span>
              <span className={s.accountText}>
                <span className={s.accountName}>{user?.username ?? tr('未登录')}</span>
                <SyncLine />
              </span>
            </button>
          }
          items={[
            { key: 'theme', label: dark ? '切换到浅色' : '切换到深色', icon: dark ? <Sun /> : <Moon />, onSelect: () => toggleTheme() },
            { key: 'locale', label: locale === 'zh-CN' ? tr('切换到英文') : 'Switch to Chinese', icon: <Languages />, onSelect: toggleLocale },
            { key: 'sep-pref', type: 'separator' },
            { key: 'account', label: '账号', icon: <UserRound />, onSelect: () => openSettings('account') },
            { key: 'settings', label: '设置', icon: <Settings />, hint: 'Ctrl ,', onSelect: () => openSettings('home') },
            { key: 'sync', label: '立即同步', icon: <RefreshCw />, onSelect: () => requestSyncAll({ retryFailed: true }) },
            ...(conflictCount > 0
              ? [{ key: 'conflicts', label: '处理同步冲突', icon: <TriangleAlert />, onSelect: () => setConflictsOpen(true) }]
              : []),
            { key: 'tour', label: '功能导览', icon: <Compass />, onSelect: () => openOnboardingTour() },
            { key: 'guide', label: '新手引导 / Demo', icon: <Rocket />, onSelect: () => openOnboardingQuickstart() },
            { key: 'sep', type: 'separator' },
            {
              key: 'logout',
              label: '退出登录',
              icon: <LogOut />,
              tone: 'danger',
              onSelect: () => {
                logout()
                navigate('/login', { replace: true })
              },
            },
          ]}
        />
        <span className={s.accountTools}>
          <IconButton label="设置" kbd={['Ctrl', ',']} size="sm" onClick={() => openSettings('home')}>
            <Settings />
          </IconButton>
        </span>
      </div>
    </aside>
  )
  return mobile ? (
    <RDialog.Content asChild aria-describedby={undefined}>{content}</RDialog.Content>
  ) : content
}

function SyncLine() {
  useLocaleStore(st => st.locale)
  const localeSyncFailed = useLocaleStore(st => st.localeSyncFailed)
  const { status, online, failedCount, conflictCount } = useSyncStatus()
  let state: 'synced' | 'syncing' | 'offline' | 'error' | 'conflict' = 'synced'
  let text = ''
  if (conflictCount > 0) {
    state = 'conflict'
    text = tr('有同步冲突')
  } else if (!online || status === 'offline') {
    state = 'offline'
    text = tr('离线 · 改动稍后同步')
  } else if (status === 'syncing') {
    state = 'syncing'
    text = tr('同步中…')
  } else if (status === 'error' || failedCount > 0) {
    state = 'error'
    text = failedCount > 0 ? trf('同步失败 {0}', [failedCount]) : tr('同步出错')
  }
  if (state === 'synced' && !localeSyncFailed) return null
  return (
    <span className={s.syncLine} data-state={state}>
      {state !== 'synced' && (
        <>
          <i className={s.syncDot} />
          <span className={s.syncText}>{text}</span>
        </>
      )}
      {localeSyncFailed && <span role="status">{tr('界面语言已切换，但账号语言偏好同步失败。请稍后重新切换以重试。')}</span>}
    </span>
  )
}

/** A dedicated, focusable entry to the conflict resolver (never nested in the menu trigger). */
function ConflictButton() {
  const { conflictCount } = useSyncStatus()
  const setConflictsOpen = useShell(st => st.setConflictsOpen)
  if (conflictCount <= 0) return null
  return (
    <button type="button" className={s.conflictButton} onClick={() => setConflictsOpen(true)}>
      <TriangleAlert aria-hidden />
      <span className={s.conflictText}>待处理 {conflictCount}</span>
    </button>
  )
}

function readCachedSystemUpdate(): SystemUpdateInfo | null {
  try {
    const raw = localStorage.getItem('sys_update_last')
    return raw ? (JSON.parse(raw) as SystemUpdateInfo) : null
  } catch {
    return null
  }
}

function SidebarUpdateButton({ collapsed = false, authenticated }: { collapsed?: boolean; authenticated: boolean }) {
  const desktop = isDesktopUpdaterAvailable()
  const [systemInfo, setSystemInfo] = useState<SystemUpdateInfo | null>(readCachedSystemUpdate)
  const [desktopState, setDesktopState] = useState<DesktopUpdateState | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!authenticated || !desktop) return

    const onUpdateInfo = (event: Event) => {
      const detail = (event as CustomEvent<SystemUpdateInfo | null>).detail
      if (detail) setSystemInfo(detail)
    }
    const onStorage = (event: StorageEvent) => {
      if (event.key !== 'sys_update_last') return
      setSystemInfo(readCachedSystemUpdate())
    }
    window.addEventListener(APP_UPDATE_INFO_EVENT, onUpdateInfo)
    window.addEventListener('storage', onStorage)

    void getDesktopUpdateState().then(setDesktopState).catch(() => undefined)
    const offDesktop = subscribeDesktopUpdateState(setDesktopState)

    return () => {
      window.removeEventListener(APP_UPDATE_INFO_EVENT, onUpdateInfo)
      window.removeEventListener('storage', onStorage)
      offDesktop?.()
    }
  }, [authenticated, desktop])

  if (!authenticated || !desktop) return null

  const staleManifestAfterUpgrade = Boolean(
    desktopState?.currentVersion &&
    systemInfo?.latest_version &&
    systemInfo.latest_version === desktopState.currentVersion,
  )
  const effectiveSystemInfo =
    staleManifestAfterUpgrade || desktopState?.phase === 'not-available'
      ? null
      : systemInfo

  const phase = desktopState?.phase
  const isDownloading = phase === 'downloading'
  const isDownloaded = phase === 'downloaded'
  const hasUpdate = hasDownloadableUpdate(effectiveSystemInfo, desktopState) || isDownloading || isDownloaded
  const latestVersion = getDisplayedLatestVersion(effectiveSystemInfo, desktopState)
  if (!hasUpdate || !latestVersion) return null

  const progressPercent = Math.max(0, Math.min(100, Math.round(desktopState?.progressPercent ?? 0)))
  const autoInstallPending = Boolean(desktopState?.autoInstallPending)

  const handleClick = async () => {
    if (busy) return
    setBusy(true)
    try {
      if (isDownloaded) {
        await quitAndInstallDesktopUpdate()
        return
      }
      if (phase === 'available' || phase === 'downloading') {
        const next = await downloadDesktopUpdate()
        setDesktopState(next)
        return
      }
      const checked = await checkForDesktopUpdate()
      setDesktopState(checked)
      if (checked.phase === 'downloaded') {
        await quitAndInstallDesktopUpdate()
        return
      }
      if (checked.phase === 'available' || checked.phase === 'downloading') {
        const next = await downloadDesktopUpdate()
        setDesktopState(next)
        return
      }
      if (checked.phase === 'not-available') {
        toast.success('当前已是最新版本')
      } else if (checked.error || checked.message) {
        toast.error(checked.error || checked.message)
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error, '下载更新失败，请稍后重试'))
    } finally {
      setBusy(false)
    }
  }

  const tooltipLabel = isDownloading
    ? (autoInstallPending ? `更新下载中 ${progressPercent}%（完成后自动安装）` : `更新并安装 v${latestVersion}（后台下载 ${progressPercent}%）`)
    : isDownloaded
      ? `更新并安装 v${latestVersion}（已下载就绪）`
      : `更新并安装 v${latestVersion}`

  return (
    <Tooltip label={tooltipLabel} side="right" disabled={!collapsed}>
      <button
        type="button"
        className={s.updateButton}
        data-phase={isDownloaded ? 'downloaded' : isDownloading ? 'downloading' : 'available'}
        data-pending-install={autoInstallPending || undefined}
        aria-label={tooltipLabel}
        disabled={busy || (isDownloading && autoInstallPending)}
        onClick={() => void handleClick()}
      >
        <span className={s.updateIcon} aria-hidden="true">
          {isDownloaded ? <RotateCw /> : <Download />}
          <span className={s.updateDot} />
        </span>
        <span className={s.updateBody}>
          <span className={s.updateTop}>
            <span className={s.updateTitle}>
              {isDownloading && autoInstallPending ? `下载中 ${progressPercent}%` : '更新并安装'}
            </span>
            <span className={s.updateMeta}>
              {isDownloading ? `${progressPercent}%` : `v${latestVersion}`}
            </span>
          </span>
          {isDownloading && (
            <span
              className={s.updateProgressTrack}
              role="progressbar"
              aria-label="侧栏更新下载进度"
              aria-valuenow={progressPercent}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <span className={s.updateProgressFill} style={{ width: `${progressPercent}%` }} />
            </span>
          )}
        </span>
      </button>
    </Tooltip>
  )
}

function FocusDock({ onOpen }: { onOpen: () => void }) {
  const isRunning = usePomodoroStore(st => st.isRunning)
  const isPaused = usePomodoroStore(st => st.isPaused)
  const remaining = usePomodoroStore(st => st.remainingTime)
  const duration = usePomodoroStore(st => st.duration)
  const task = usePomodoroStore(st => st.currentTask)
  const mode = usePomodoroStore(st => st.timerMode)
  if (!isRunning && !isPaused) return null
  const progress = duration > 0 ? 1 - remaining / (duration * 60) : 0
  const color = mode === 'break' ? 'var(--mx-success)' : 'var(--mx-evidence)'
  return (
    <button
      type="button"
      className={s.focusDock}
      data-paused={isPaused || undefined}
      onClick={onOpen}
      aria-label={trf('{0} {1}，打开专注页', [tr(mode === 'break' ? '休息中' : '专注中'), formatClock(remaining)])}
    >
      <ProgressRing value={progress} size={30} stroke={3} color={color}>
        <span className={s.focusPulse} style={{ color }} />
      </ProgressRing>
      <span className={s.focusMeta}>
        <span className={s.focusTime}>{formatClock(remaining)}</span>
        <span className={s.focusLabel}>
          {isPaused ? '已暂停' : mode === 'break' ? '休息中' : '专注中'}
          {task && mode !== 'break' ? ` · ${task}` : ''}
        </span>
      </span>
    </button>
  )
}
