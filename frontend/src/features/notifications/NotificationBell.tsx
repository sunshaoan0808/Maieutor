import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { Bell, CheckCheck, RefreshCw, TriangleAlert } from 'lucide-react'
import { Button, IconButton, Spinner } from '../../ui/controls'
import { Dialog } from '../../ui/overlays'
import { useAuthStore } from '../../stores/authStore'
import { useShell } from '../../app/shell/shellStore'
import { routeWithCoachAttempt, safeInternalRoute } from '../../app/coachRoutes'
import { tr, trf } from '../../i18n'
import { aiIssuesKeyPrefix, useAIIssues } from '../aiIssues/useAIIssues'
import { formatStamp } from '../../lib/dates'
import { getApiErrorMessage } from '../../services/apiClient'
import type { AccountExportJob } from '../../services/accountApi'
import { startCoachNudgeAction } from '../../services/coachApi'
import { captureApiSession, type ApiSessionScope } from '../../services/sessionScope'
import {
  getNotificationUnreadCount, listNotifications, markAllNotificationsRead, markNotificationRead,
  type NotificationPage, type UserNotification,
} from '../../services/notificationApi'
import s from './notifications.module.css'

const PAGE_SIZE = 20
const MAX_OFFSET = 1000
const KIND_LABELS: Record<string, string> = {
  coach: '教练建议', progress: '进度提醒', app_update: '版本更新', review: '复习提醒',
  chatgpt_sync: 'ChatGPT 同步', memory: '待确认记忆', analysis: '阶段性分析', wrong_question: '待确认错题',
}
type ReadIntent = { type: 'all' } | { type: 'one'; item: UserNotification; open: boolean }

/** Producers elsewhere in the app call this after something may have landed in the bell. */
export function refreshNotifications(qc: QueryClient) {
  void qc.invalidateQueries({ queryKey: ['notifications'] })
}

function sessionActive(scope: ApiSessionScope, userId: number) {
  try { scope.assertActive(); return scope.userId === userId } catch { return false }
}

function formatDate(value: string) {
  return formatStamp(value)
}

/** Only same-origin in-app paths are ever followed. */
function destination(item: UserNotification): string | null {
  const route = safeInternalRoute(item.route)
  if (!route) return null
  try {
    const parsed = new URL(route, window.location.origin)
    return parsed.origin === window.location.origin ? parsed.pathname + parsed.search + parsed.hash : null
  } catch { return null }
}

const isCoachNudge = (item: UserNotification) => item.kind === 'coach' && item.source_type === 'coach_nudge' && !!item.source_id
const isAIIssue = (item: UserNotification) => item.source_type === 'ai_issue'
const isAccountExport = (item: UserNotification) =>
  item.source_type === 'account_export' || destination(item) === '/settings?section=account'
const canOpen = (item: UserNotification) =>
  isAIIssue(item) || isAccountExport(item) || item.kind === 'app_update' || isCoachNudge(item) || destination(item) !== null

/**
 * The bell keeps every notification Mnemox sent on its own for 30 days. It never pops anything up:
 * only high-priority coach nudges interrupt, and those are presented by the coach behaviour.
 */
export function NotificationBell({ ready }: { ready: boolean }) {
  const userId = useAuthStore(state => state.user?.id)
  // A new instance owns every request and all local state for this account.
  return userId ? <AccountNotificationBell key={userId} userId={userId} ready={ready} /> : null
}

function AccountNotificationBell({ userId, ready }: { userId: number; ready: boolean }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const scope = useMemo(() => captureApiSession(), [userId])
  const [active, setActive] = useState(() => sessionActive(scope, userId))
  const [open, setOpen] = useState(false)
  const [unreadOnly, setUnreadOnly] = useState(false)
  const [page, setPage] = useState(0)
  const [pending, setPending] = useState<number | 'all' | null>(null)
  const mutationLock = useRef(false)
  const [failure, setFailure] = useState<{ message: string; intent: ReadIntent } | null>(null)
  const accountKey = ['notifications', userId] as const
  const countKey = [...accountKey, 'count'] as const
  const listKey = [...accountKey, 'list', unreadOnly, page] as const

  useEffect(() => {
    const stop = () => { setActive(false); setOpen(false) }
    scope.signal.addEventListener('abort', stop)
    return () => scope.signal.removeEventListener('abort', stop)
  }, [scope])

  const unread = useQuery({
    queryKey: countKey,
    queryFn: async ({ signal }) => {
      if (!sessionActive(scope, userId)) throw new DOMException('登录会话已变化', 'AbortError')
      return getNotificationUnreadCount(signal, scope)
    },
    enabled: ready && active,
    staleTime: 10_000, refetchInterval: 60_000, refetchIntervalInBackground: false,
    refetchOnWindowFocus: true, retry: false,
  })
  const list = useQuery({
    queryKey: listKey,
    queryFn: async ({ signal }) => {
      if (!sessionActive(scope, userId)) throw new DOMException('登录会话已变化', 'AbortError')
      return listNotifications({ limit: PAGE_SIZE, offset: page * PAGE_SIZE, unreadOnly }, signal, scope)
    },
    enabled: ready && active && open,
    staleTime: 0, refetchOnWindowFocus: true, retry: false,
    // Settings may have closed before its first status refresh. Only recheck
    // the open first page while waiting for a recently requested export.
    refetchInterval: query => {
      if (!open || page !== 0 || query.state.error) return false
      const exports = qc.getQueryState<AccountExportJob[]>(['account', 'exports', userId])
      const job = exports?.data?.[0]
      if (!job || !exports || Date.now() - exports.dataUpdatedAt > 60_000) return false
      if (job.status !== 'pending' && job.status !== 'running') return false
      const delivered = query.state.data?.items.some(item => isAccountExport(item) && item.source_id === String(job.id))
      return delivered ? false : 2500
    },
  })

  useEffect(() => {
    if (list.isSuccess && list.data.items.length === 0 && page > 0 && !list.isFetching) setPage(value => Math.max(0, value - 1))
  }, [list.data, list.isFetching, list.isSuccess, page])

  const openPanel = () => {
    if (!sessionActive(scope, userId)) return
    useShell.getState().setOnboardingOpen(false)
    setOpen(true)
  }

  const follow = async (item: UserNotification) => {
    if (!sessionActive(scope, userId)) return
    setOpen(false)
    if (item.kind === 'app_update') { useShell.getState().openSettings('system'); return }
    const route = destination(item)
    if (isAIIssue(item)) { useShell.getState().openSettings('ai', 'issues'); return }
    if (isAccountExport(item)) {
      void qc.invalidateQueries({ queryKey: ['account', 'exports', userId] })
      useShell.getState().openSettings('account')
      return
    }
    if (isCoachNudge(item)) {
      // The same action the coach popup offers; an expired suggestion falls back to its page or the workbench.
      const started = await startCoachNudgeAction(item.source_id!)
      if (!sessionActive(scope, userId)) return
      const target = safeInternalRoute(started?.nudge.route) ?? route
      if (started && target) navigate(routeWithCoachAttempt(target, started.attempt, started.nudge.id))
      else navigate(route ?? '/agent')
      return
    }
    if (route) navigate(route)
  }

  const performRead = async (intent: ReadIntent) => {
    if (mutationLock.current || !sessionActive(scope, userId)) return
    mutationLock.current = true
    setPending(intent.type === 'all' ? 'all' : intent.item.id)
    setFailure(null)
    try {
      // Prevent an earlier GET from overwriting the read confirmation.
      await qc.cancelQueries({ queryKey: accountKey })
      scope.assertActive()
      const result = intent.type === 'all' ? await markAllNotificationsRead(scope) : await markNotificationRead(intent.item.id, scope)
      scope.assertActive()
      qc.setQueryData<number>(countKey, result.unread_count)
      qc.setQueriesData<NotificationPage>({ queryKey: [...accountKey, 'list'] }, previous => previous ? {
        ...previous, unread_count: result.unread_count,
        items: previous.items.map(item => intent.type === 'all' || item.id === intent.item.id ? { ...item, read: true } : item),
      } : previous)
      if (unreadOnly) setPage(0)
      // The server count is a snapshot: refetch to include concurrent arrivals.
      void qc.invalidateQueries({ queryKey: accountKey })
      if (intent.type === 'one' && intent.open) void follow(intent.item)
    } catch (error) {
      if (sessionActive(scope, userId)) setFailure({ message: getApiErrorMessage(error, '通知操作失败，请重试。'), intent })
    } finally {
      mutationLock.current = false
      if (sessionActive(scope, userId)) setPending(null)
    }
  }

  const act = (item: UserNotification) => {
    if (mutationLock.current || !sessionActive(scope, userId)) return
    if (item.read) void follow(item)
    else void performRead({ type: 'one', item, open: true })
  }
  const aiIssues = useAIIssues({ enabled: ready && active, poll: true })
  const activeIssues = ready ? aiIssues.items : []
  const issueCount = activeIssues.length
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: accountKey })
    void qc.invalidateQueries({ queryKey: aiIssuesKeyPrefix(userId) })
  }
  // Whichever answer is newer wins, so opening the panel corrects a stale badge right away.
  const count = (list.data && list.dataUpdatedAt >= unread.dataUpdatedAt ? list.data.unread_count : unread.data) ?? 0
  const currentItems = (list.data?.items ?? []).filter(item => !unreadOnly || !item.read)
  const badgeCount = count > 0 ? count : issueCount
  const bellLabel =
    count > 0 && issueCount > 0
      ? `通知（${count} 条未读，${issueCount} 项模型问题）`
      : count > 0
        ? `通知（${count} 条未读）`
        : issueCount > 0
          ? `通知（${issueCount} 项模型问题）`
          : '通知'
  if (!active) return null

  return <>
    <span className={s.bellWrap}>
      <IconButton
        label={bellLabel} disabled={!ready}
        active={open} onClick={openPanel} aria-haspopup="dialog"
      ><Bell /></IconButton>
      {badgeCount > 0 && <span className={s.badge} aria-hidden>{badgeCount > 99 ? '99+' : badgeCount}</span>}
      {unread.isError && !badgeCount && <span className={s.unavailable} aria-hidden>!</span>}
    </span>
    <Dialog open={open} onOpenChange={setOpen} title="通知" description="启问主动发给你的提醒都在这里，保留最近 30 天。" width={40}>
      <div className={s.toolbar}>
        <div className={s.filters} role="group" aria-label="通知筛选">
          <Button size="sm" variant={!unreadOnly ? 'soft' : 'ghost'} aria-pressed={!unreadOnly}
            disabled={pending !== null} onClick={() => { setUnreadOnly(false); setPage(0); setFailure(null) }}>全部</Button>
          <Button size="sm" variant={unreadOnly ? 'soft' : 'ghost'} aria-pressed={unreadOnly}
            disabled={pending !== null} onClick={() => { setUnreadOnly(true); setPage(0); setFailure(null) }}>未读</Button>
        </div>
        <div className={s.actions}>
          <Button size="sm" variant="ghost" icon={<CheckCheck />} disabled={!count || pending !== null}
            loading={pending === 'all'} onClick={() => void performRead({ type: 'all' })}>全部已读</Button>
          <IconButton label="刷新通知" size="sm" disabled={pending !== null || list.isFetching} onClick={refresh}><RefreshCw /></IconButton>
        </div>
      </div>
      {activeIssues.length > 0 && (
        <div className={s.issueBanner} role="status">
          <div className={s.issueBannerHead}>
            <TriangleAlert size={16} aria-hidden />
            <strong>{trf('模型异常提醒（{0} 项）', [activeIssues.length])}</strong>
          </div>
          <p className={s.issueBannerBody}>
            {activeIssues.slice(0, 2).map(issue => tr(issue.title)).join('、') || tr('在模型设置中查看原因和恢复步骤。')}
          </p>
          <div className={s.issueBannerActions}>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                setOpen(false)
                useShell.getState().openSettings('ai', 'issues')
              }}
            >
              查看模型设置
            </Button>
          </div>
        </div>
      )}
      {failure && <div className={s.error} role="alert">
        <span>{failure.message}</span>
        <Button size="sm" disabled={pending !== null} onClick={() => void performRead(failure.intent)}>重试</Button>
      </div>}
      {list.isError && <div className={s.error} role="alert">
        <span>通知加载失败，请重试。</span>
        <Button size="sm" disabled={list.isFetching} onClick={() => void list.refetch()}>重试</Button>
      </div>}
      {list.isPending && <div className={s.empty} role="status"><Spinner /> 正在加载通知…</div>}
      {list.isSuccess && currentItems.length === 0 && activeIssues.length === 0 && <p className={s.empty}>{unreadOnly ? '没有未读通知' : '最近 30 天暂无通知'}</p>}
      <ul className={s.list} aria-label="通知列表" aria-busy={list.isFetching || pending !== null}>
        {currentItems.map(item => <li key={item.id} className={s.item} data-unread={!item.read || undefined}>
          <div className={s.meta}>
            <span>{tr(KIND_LABELS[item.kind] || '系统通知')}</span>
            {item.priority === 'high' && <span className={s.high}>重要</span>}
            {!item.read && <span className={s.unread}>未读</span>}
            <time dateTime={item.created_at}>{formatDate(item.created_at)}</time>
          </div>
          <h3>{tr(item.title)}</h3>
          {isAIIssue(item) ? <p className={s.body}>{tr('在模型设置中查看原因和恢复步骤。')}</p>
            : item.body && <p className={s.body}>{tr(item.body)}</p>}
          <div className={s.itemActions}>
            {!item.read && <Button size="sm" variant="ghost" disabled={pending !== null} loading={pending === item.id}
              onClick={() => void performRead({ type: 'one', item, open: false })}>标为已读</Button>}
            {canOpen(item) && <Button size="sm" disabled={pending !== null} onClick={() => act(item)}>{tr(item.action_label || '查看')}</Button>}
          </div>
        </li>)}
      </ul>
      {(page > 0 || list.data?.has_more) && <div className={s.pagination}>
        <Button size="sm" disabled={page === 0 || list.isFetching || pending !== null} onClick={() => setPage(value => Math.max(0, value - 1))}>上一页</Button>
        <span>{`第 ${page + 1} 页`}</span>
        <Button size="sm" disabled={!list.data?.has_more || page * PAGE_SIZE >= MAX_OFFSET || list.isFetching || pending !== null}
          onClick={() => setPage(value => value + 1)}>下一页</Button>
      </div>}
    </Dialog>
  </>
}
