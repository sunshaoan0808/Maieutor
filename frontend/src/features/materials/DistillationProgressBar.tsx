import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useInRouterContext, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowUpRight,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Clock3,
  Download,
  Loader2,
  Play,
  RotateCw,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-react'
import { getLocale, tr, trf } from '../../i18n'
import {
  getDistillationSettings,
  updateDistillationSettings,
  type DistillationConcurrencySettings,
} from '../../services/aiSettingsApi'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  cancelFolderDistillation,
  cancelMaterialDistillation,
  disableMaterialDistillation,
  exportFolderDistillationSkill,
  getDistillationUpgradeStatus,
  getFolderDistillation,
  getMaterialDistillation,
  triggerFolderDistillation,
  triggerLegacyDistillationUpgrade,
  triggerMaterialDistillation,
  type BookDistillationProgress,
  type ChapterDistillationProgress,
  type DistillationDifficultyTier,
  type DistillationUpgradeStatus,
  type FolderCollectionMode,
  type FolderDistillationOverview,
  type FolderSourceProfile,
  type FolderSynthesis,
  type MaterialDistillationOverview,
  type PerspectiveTension,
  type TopicRoutingEntry,
} from '../../services/materialApi'
import { toast } from '../../ui'
import s from './distillationProgress.module.css'

const UPGRADE_DISMISS_PREFIX = 'maieutor:dismiss-distill-upgrade:'

/**
 * Prevent visible progress percentages from ticking backwards within a single active
 * distillation/upgrade run (e.g. during transient retries or refetch races), while
 * resetting cleanly whenever the target scope changes or the run terminates.
 */
function useMonotonicActivePercent(scopeKey: string, rawPct: number, isActive: boolean): number {
  const clamped = Math.max(0, Math.min(100, Math.round(Number.isFinite(rawPct) ? rawPct : 0)))
  const stateRef = useRef<{ scope: string; maxPct: number }>({ scope: scopeKey, maxPct: clamped })
  if (stateRef.current.scope !== scopeKey || !isActive || clamped >= 100) {
    stateRef.current = { scope: scopeKey, maxPct: clamped }
    return clamped
  }
  const next = Math.max(stateRef.current.maxPct, clamped)
  stateRef.current = { scope: scopeKey, maxPct: next }
  return next
}

const DEFAULT_CONCURRENCY_SETTINGS: DistillationConcurrencySettings = {
  concurrency: null,
  effective_concurrency: 5,
  is_local_provider: false,
  default_cloud: 5,
  default_local: 1,
  min: 1,
  max: 10,
}

export function useDistillationConcurrency(enabled = true) {
  return useQuery<DistillationConcurrencySettings>({
    queryKey: ['ai', 'distillation-settings'],
    enabled: enabled && typeof getDistillationSettings === 'function',
    staleTime: 30_000,
    retry: false,
    queryFn: async () => {
      if (typeof getDistillationSettings !== 'function') return DEFAULT_CONCURRENCY_SETTINGS
      try {
        return await getDistillationSettings()
      } catch {
        return DEFAULT_CONCURRENCY_SETTINGS
      }
    },
  })
}

function concurrencySpeedTag(val: number, defaultVal: number): { text: string; tone: 'calm' | 'default' | 'fast' } {
  if (val === defaultVal) return { text: tr('默认'), tone: 'default' }
  if (val <= 2) return { text: tr('稳健'), tone: 'calm' }
  if (val <= 5) return { text: tr('标准'), tone: 'default' }
  return { text: tr('高速'), tone: 'fast' }
}

/**
 * Liquid-glass draggable concurrency slider bar (1-10, default 5) that pops out
 * while distillation is active so learners can speed up or throttle live waves.
 */
export function DistillationConcurrencyBar({
  compact = false,
  onClose,
}: {
  compact?: boolean
  onClose?: () => void
}) {
  const qc = useQueryClient()
  const query = useDistillationConcurrency(true)
  const settings = query.data ?? DEFAULT_CONCURRENCY_SETTINGS
  const minVal = Math.max(1, settings.min ?? 1)
  const maxVal = Math.max(minVal + 1, settings.max ?? 10)
  const autoDefault = settings.is_local_provider
    ? (settings.default_local || 1)
    : (settings.default_cloud || 5)
  const serverEffective = Math.max(minVal, Math.min(maxVal, settings.effective_concurrency ?? autoDefault))

  const [draftValue, setDraftValue] = useState<number | null>(null)
  const [saving, setSaving] = useState(false)
  const commitTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const latestDraftRef = useRef<number | null>(null)

  const displayValue = draftValue ?? serverEffective
  const pct = ((displayValue - minVal) / Math.max(1, maxVal - minVal)) * 100
  const speedTag = concurrencySpeedTag(displayValue, autoDefault)
  const isCustom = settings.concurrency !== null && settings.concurrency !== undefined

  useEffect(() => {
    return () => {
      if (commitTimerRef.current !== null) {
        clearTimeout(commitTimerRef.current)
      }
    }
  }, [])

  const commitValue = useCallback(
    async (next: number | null) => {
      if (commitTimerRef.current !== null) {
        clearTimeout(commitTimerRef.current)
        commitTimerRef.current = null
      }
      if (typeof updateDistillationSettings !== 'function') {
        setDraftValue(null)
        latestDraftRef.current = null
        return
      }
      if (next !== null && next === serverEffective && isCustom) {
        setDraftValue(null)
        latestDraftRef.current = null
        return
      }
      setSaving(true)
      try {
        const updated = await updateDistillationSettings(next)
        qc.setQueryData(['ai', 'distillation-settings'], updated)
        setDraftValue(null)
        latestDraftRef.current = null
        toast.success(
          updated.concurrency == null
            ? trf('已恢复默认并发（{0} 并发，下一波生效）', [updated.effective_concurrency])
            : trf('后台蒸馏并发数已设为 {0}（下一波生效）', [updated.effective_concurrency]),
        )
      } catch (err) {
        setDraftValue(null)
        latestDraftRef.current = null
        toast.error(getApiErrorMessage(err, tr('保存蒸馏并发设置失败')))
      } finally {
        setSaving(false)
      }
    },
    [qc, serverEffective, isCustom],
  )

  const handleRangeChange = (rawNext: number) => {
    const clamped = Math.max(minVal, Math.min(maxVal, Math.round(rawNext)))
    setDraftValue(clamped)
    latestDraftRef.current = clamped
    if (commitTimerRef.current !== null) {
      clearTimeout(commitTimerRef.current)
    }
    commitTimerRef.current = setTimeout(() => {
      commitTimerRef.current = null
      if (latestDraftRef.current !== null) {
        void commitValue(latestDraftRef.current)
      }
    }, 240)
  }

  const flushPendingCommit = () => {
    if (latestDraftRef.current !== null) {
      void commitValue(latestDraftRef.current)
    }
  }

  return (
    <div
      className={`${s.concurrencyTray} ${compact ? s.concurrencyTrayCompact : ''}`}
      role="group"
      aria-label={tr('蒸馏并发数调节')}
      data-saving={saving ? 'true' : undefined}
    >
      <div className={s.concurrencyHead}>
        <div className={s.concurrencyTitleRow}>
          <SlidersHorizontal size={12} strokeWidth={1.6} className={s.concurrencyIcon} aria-hidden />
          <span className={s.concurrencyTitle}>{tr('蒸馏并发')}</span>
          <span className={`${s.concurrencyValuePill} mx-num`}>
            {trf('{0} 并发', [displayValue])}
          </span>
          <span className={s.concurrencyModeTag} data-tone={speedTag.tone}>
            {speedTag.text}
          </span>
        </div>
        <div className={s.concurrencyActions}>
          {(isCustom || displayValue !== autoDefault) && (
            <button
              type="button"
              className={s.concurrencyResetBtn}
              disabled={saving}
              onClick={() => void commitValue(null)}
            >
              {trf('恢复默认 ({0})', [autoDefault])}
            </button>
          )}
          {onClose && (
            <button
              type="button"
              className={s.concurrencyCloseBtn}
              onClick={onClose}
              title={tr('收起并发调节条')}
              aria-label={tr('收起并发调节条')}
            >
              <X size={12} strokeWidth={1.7} aria-hidden />
            </button>
          )}
        </div>
      </div>

      <div className={s.concurrencySliderRow}>
        <input
          type="range"
          className={s.concurrencyRange}
          min={minVal}
          max={maxVal}
          step={1}
          value={displayValue}
          disabled={saving}
          aria-label={tr('蒸馏并发数')}
          aria-valuemin={minVal}
          aria-valuemax={maxVal}
          aria-valuenow={displayValue}
          style={{ ['--conc-pct' as string]: `${pct}%` }}
          onChange={e => handleRangeChange(Number(e.target.value))}
          onPointerUp={flushPendingCommit}
          onTouchEnd={flushPendingCommit}
          onKeyUp={flushPendingCommit}
        />
        <div className={`${s.concurrencyScale} mx-num`}>
          <button
            type="button"
            className={s.concurrencyStopBtn}
            data-active={displayValue === minVal ? 'true' : undefined}
            disabled={saving}
            onClick={() => void commitValue(minVal)}
          >
            {minVal}
          </button>
          <button
            type="button"
            className={s.concurrencyStopBtn}
            data-active={displayValue === autoDefault ? 'true' : undefined}
            disabled={saving}
            onClick={() => void commitValue(autoDefault)}
          >
            {trf('{0} 默认', [autoDefault])}
          </button>
          <button
            type="button"
            className={s.concurrencyStopBtn}
            data-active={displayValue === maxVal ? 'true' : undefined}
            disabled={saving}
            onClick={() => void commitValue(maxVal)}
          >
            {maxVal}
          </button>
        </div>
      </div>

      {!compact && (
        <div className={s.concurrencyHint}>
          {settings.is_local_provider
            ? trf('本地模型默认 {0} 并发防爆内存，高配机器可向右拖高至 {1} 提速', [autoDefault, maxVal])
            : trf('拖动滑块自由调节 {0}–{1} 路并行（默认 {2} 并发），下一波立即生效', [minVal, maxVal, autoDefault])}
        </div>
      )}
    </div>
  )
}

function readUpgradeDismissed(version: string): boolean {
  if (!version) return false
  try {
    return sessionStorage.getItem(`${UPGRADE_DISMISS_PREFIX}${version}`) === '1'
  } catch {
    return false
  }
}

function writeUpgradeDismissed(version: string): void {
  if (!version) return
  try {
    sessionStorage.setItem(`${UPGRADE_DISMISS_PREFIX}${version}`, '1')
  } catch {
    // Ignore storage errors in restricted browser environments.
  }
}

export function formatEstimatedTokens(tokens: number): string {
  if (!Number.isFinite(tokens) || tokens <= 0) return '0'
  const n = Math.round(tokens)
  if (n < 1000) return String(n)
  if (getLocale() === 'en-US') {
    if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`
    return `${(n / 1000).toFixed(n >= 100_000 ? 0 : 1).replace(/\.0$/, '')}k`
  }
  if (n >= 100_000_000) {
    return trf('{0} 亿', [(n / 100_000_000).toFixed(1).replace(/\.0$/, '')])
  }
  if (n >= 10_000) {
    return trf('{0} 万', [(n / 10_000).toFixed(n >= 1_000_000 ? 0 : 1).replace(/\.0$/, '')])
  }
  return `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k`
}

function shortLeafTitle(raw: string): string {
  const parts = String(raw || '')
    .split('/')
    .map(part => part.trim())
    .filter(Boolean)
  const leaf = parts[parts.length - 1] || raw
  return leaf.replace(/\.(md|txt|pdf|docx|html?)$/i, '') || leaf
}

export function useDistillationUpgradeStatus() {
  return useQuery<DistillationUpgradeStatus | null>({
    queryKey: ['distillation', 'upgrade-status'],
    enabled: typeof getDistillationUpgradeStatus === 'function',
    retry: false,
    staleTime: 30_000,
    refetchInterval: query => {
      const data = query.state.data
      return data?.is_upgrading ||
        (data?.queued_or_running_count ?? 0) > 0 ||
        Boolean(data?.batch_progress?.is_active)
        ? 3_000
        : false
    },
    queryFn: async () => {
      if (typeof getDistillationUpgradeStatus !== 'function') return null
      try {
        return await getDistillationUpgradeStatus()
      } catch {
        return null
      }
    },
  })
}

export function DistillationUpgradeBanner({
  variant = 'header-pill',
  className,
}: {
  variant?: 'header-pill' | 'sidebar-dock' | 'page-strip' | 'inline'
  className?: string
}) {
  const qc = useQueryClient()
  const query = useDistillationUpgradeStatus()
  const status = query.data
  const [submitting, setSubmitting] = useState(false)
  const [popoverOpen, setPopoverOpen] = useState(false)
  const [popoverPos, setPopoverPos] = useState<{ top: number; left: number; width: number } | null>(null)
  const [dismissedVersion, setDismissedVersion] = useState<string | null>(null)
  const dockRef = useRef<HTMLDivElement | null>(null)
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const popoverRef = useRef<HTMLDivElement | null>(null)
  const prevUpgradingRef = useRef(false)
  const prevCompletedRef = useRef(0)
  const prevBatchActiveRef = useRef(false)
  const prevBatchCompletedRef = useRef(0)

  const isUpgrading = Boolean(
    status && (status.is_upgrading || (status.queued_or_running_count ?? 0) > 0),
  )
  const completedJobs = status?.upgrade_completed_jobs ?? 0
  const hasLegacyUpgrades = Boolean(status?.has_legacy_upgrades)
  const batch = status?.batch_progress ?? null
  const batchCompletedJobs = batch?.completed_jobs ?? 0
  const isBatchActive = Boolean(
    batch?.is_active &&
      (batch.total_jobs > 0 || batch.running_count > 0 || batch.queued_count > 0),
  )

  const updatePopoverPosition = useCallback(() => {
    const el = triggerRef.current
    if (!el || typeof window === 'undefined') return
    const rect = el.getBoundingClientRect()
    const width = Math.min(312, Math.max(248, window.innerWidth - 24))
    const left = Math.max(12, Math.min(rect.left, window.innerWidth - width - 12))
    const top = Math.max(12, Math.min(rect.bottom + 8, window.innerHeight - 24))
    setPopoverPos({ top, left, width })
  }, [])

  // Live-refresh active material views as upgrade jobs finish, and notify once when done.
  useEffect(() => {
    if (!status) return
    if (isUpgrading && completedJobs > prevCompletedRef.current) {
      void qc.invalidateQueries({ queryKey: ['material', 'distillation'] })
      void qc.invalidateQueries({ queryKey: ['material', 'workspace'] })
      void qc.invalidateQueries({ queryKey: ['material', 'folder-distillation'] })
    }
    if (prevUpgradingRef.current && !isUpgrading && !hasLegacyUpgrades) {
      void qc.invalidateQueries({ queryKey: ['material', 'distillation'] })
      void qc.invalidateQueries({ queryKey: ['material', 'workspace'] })
      void qc.invalidateQueries({ queryKey: ['material', 'folder-distillation'] })
      void qc.invalidateQueries({ queryKey: ['concepts', 'graph'] })
      toast.success(tr('新版蒸馏升级已完成'))
    } else if (prevUpgradingRef.current && !isUpgrading && hasLegacyUpgrades) {
      void qc.invalidateQueries({ queryKey: ['material', 'distillation'] })
      void qc.invalidateQueries({ queryKey: ['material', 'workspace'] })
      toast.error(
        status.last_failure_reason
          ? trf('升级未完成：{0}', [status.last_failure_reason])
          : tr('升级暂未完成，请展开查看原因或点击重试'),
      )
    }
    if (isBatchActive && batchCompletedJobs > prevBatchCompletedRef.current) {
      void qc.invalidateQueries({ queryKey: ['material', 'distillation'] })
      void qc.invalidateQueries({ queryKey: ['material', 'workspace'] })
      void qc.invalidateQueries({ queryKey: ['material', 'folder-distillation'] })
      void qc.invalidateQueries({ queryKey: ['materials'] })
    }
    if (prevBatchActiveRef.current && !isBatchActive && !isUpgrading) {
      void qc.invalidateQueries({ queryKey: ['material', 'distillation'] })
      void qc.invalidateQueries({ queryKey: ['material', 'workspace'] })
      void qc.invalidateQueries({ queryKey: ['material', 'folder-distillation'] })
      void qc.invalidateQueries({ queryKey: ['materials'] })
      void qc.invalidateQueries({ queryKey: ['concepts', 'graph'] })
      toast.success(tr('后台知识蒸馏已完成'))
    }
    prevUpgradingRef.current = isUpgrading
    prevCompletedRef.current = completedJobs
    prevBatchActiveRef.current = isBatchActive
    prevBatchCompletedRef.current = batchCompletedJobs
  }, [
    status,
    isUpgrading,
    completedJobs,
    hasLegacyUpgrades,
    isBatchActive,
    batchCompletedJobs,
    qc,
  ])

  // Close floating glass popover on outside click or Escape, and keep portal anchored on resize/scroll.
  useEffect(() => {
    if (!popoverOpen) return
    if (variant === 'header-pill') {
      updatePopoverPosition()
    }
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (dockRef.current?.contains(target)) return
      if (triggerRef.current?.contains(target)) return
      if (popoverRef.current?.contains(target)) return
      setPopoverOpen(false)
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPopoverOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    if (variant === 'header-pill') {
      window.addEventListener('resize', updatePopoverPosition)
      window.addEventListener('scroll', updatePopoverPosition, true)
    }
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
      if (variant === 'header-pill') {
        window.removeEventListener('resize', updatePopoverPosition)
        window.removeEventListener('scroll', updatePopoverPosition, true)
      }
    }
  }, [popoverOpen, variant, updatePopoverPosition])

  const runningCount = status?.running_count ?? 0
  const queuedCount = status?.queued_count ?? Math.max(0, (status?.queued_or_running_count ?? 0) - runningCount)
  const totalJobs = Math.max(
    status?.upgrade_total_jobs ?? 0,
    completedJobs + runningCount + queuedCount,
    status?.queued_or_running_count ?? 0,
  )
  const rawUpgradePct =
    typeof status?.upgrade_percent === 'number'
      ? Math.max(0, Math.min(100, Math.round(status.upgrade_percent)))
      : totalJobs > 0
        ? Math.max(2, Math.min(99, Math.round((completedJobs / totalJobs) * 100)))
        : 12
  const busy = submitting || isUpgrading
  const isHeaderPill = variant === 'header-pill'
  const showBatchLive = isHeaderPill && !busy && isBatchActive
  const isLiveHeader = busy || showBatchLive
  const batchRunningCount = batch?.running_count ?? 0
  const batchQueuedCount = batch?.queued_count ?? 0
  const batchTotalJobs = Math.max(
    batch?.total_jobs ?? 0,
    batchCompletedJobs + batchRunningCount + batchQueuedCount,
  )
  const rawBatchPct =
    typeof batch?.percent === 'number'
      ? Math.max(0, Math.min(100, Math.round(batch.percent)))
      : batchTotalJobs > 0
        ? Math.max(2, Math.min(99, Math.round((batchCompletedJobs / batchTotalJobs) * 100)))
        : 12
  const liveTotalJobs = showBatchLive ? batchTotalJobs : totalJobs
  const liveCompletedJobs = showBatchLive ? batchCompletedJobs : completedJobs
  const liveRunningCount = showBatchLive ? batchRunningCount : runningCount
  const liveQueuedCount = showBatchLive ? batchQueuedCount : queuedCount
  const liveRawPct = showBatchLive ? rawBatchPct : rawUpgradePct
  const liveProgressKey = showBatchLive ? `batch:${batchTotalJobs}` : `upgrade:${totalJobs}`
  const pct = useMonotonicActivePercent(liveProgressKey, liveRawPct, isLiveHeader)

  if (!status) return null

  const version = status.current_version || 'current'

  // Legacy sidebar-dock only surfaces idle upgrades; header-pill shows idle upgrade, live upgrade, & bulk distillation waves.
  if (variant === 'sidebar-dock') {
    if (busy || !hasLegacyUpgrades) return null
    if (dismissedVersion === version || readUpgradeDismissed(version)) return null
  } else if (variant === 'header-pill') {
    if (!hasLegacyUpgrades && !isLiveHeader) return null
    if (!isLiveHeader && (dismissedVersion === version || readUpgradeDismissed(version))) {
      return null
    }
  } else {
    if (!hasLegacyUpgrades && !busy) return null
    if (!busy && (dismissedVersion === version || readUpgradeDismissed(version))) {
      return null
    }
  }

  const activeTitles = (status.current_upgrading_titles ?? []).filter(Boolean)
  const liveActiveTitles = showBatchLive
    ? (batch?.current_titles ?? []).filter(Boolean)
    : activeTitles

  const formattedTotal = formatEstimatedTokens(status.estimated_total_tokens)
  const tokenTooltip = trf('输入约 {0} · 输出约 {1}，按字符估算', [
    formatEstimatedTokens(status.estimated_input_tokens),
    formatEstimatedTokens(status.estimated_output_tokens),
  ])

  const scopeText =
    status.legacy_material_count > 0
      ? status.legacy_material_count === 1
        ? tr('1 份旧版资料')
        : trf('{0} 份旧版资料', [status.legacy_material_count])
      : status.legacy_folder_count > 0
        ? status.legacy_folder_count === 1
          ? tr('1 个旧版文件夹')
          : trf('{0} 个旧版文件夹', [status.legacy_folder_count])
        : trf('{0} 项正在后台升级', [status.queued_or_running_count])

  const compactCountBadge =
    status.legacy_material_count > 0
      ? trf('{0} 份', [status.legacy_material_count])
      : status.legacy_folder_count > 0
        ? trf('{0} 个文件夹', [status.legacy_folder_count])
        : ''

  const extraFolderText =
    status.legacy_material_count > 0 && status.legacy_folder_count > 0
      ? status.legacy_folder_count === 1
        ? tr('1 个文件夹')
        : trf('{0} 个文件夹', [status.legacy_folder_count])
      : null

  const protectedText =
    status.protected_human_confirmed_count > 0
      ? status.protected_human_confirmed_count === 1
        ? tr('1 处手动修改将保留')
        : trf('{0} 处手动修改将保留', [status.protected_human_confirmed_count])
      : null

  const handleUpgradeAll = async () => {
    if (busy || typeof triggerLegacyDistillationUpgrade !== 'function') return
    setSubmitting(true)
    try {
      const res = await triggerLegacyDistillationUpgrade()
      if (variant !== 'header-pill') {
        setPopoverOpen(false)
      }
      const queuedNow = Math.max(res.queued_jobs, res.already_queued_jobs ?? 0)
      if (queuedNow > 0) {
        qc.setQueryData<DistillationUpgradeStatus | null>(
          ['distillation', 'upgrade-status'],
          prev =>
            prev
              ? {
                  ...prev,
                  is_upgrading: true,
                  queued_or_running_count: Math.max(prev.queued_or_running_count, queuedNow),
                  queued_count: Math.max(prev.queued_count ?? 0, queuedNow),
                  upgrade_total_jobs: Math.max(prev.upgrade_total_jobs ?? 0, queuedNow),
                  upgrade_percent: Math.max(prev.upgrade_percent ?? 0, 8),
                }
              : prev,
        )
      }
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['distillation'] }),
        qc.refetchQueries({ queryKey: ['distillation', 'upgrade-status'] }),
        qc.invalidateQueries({ queryKey: ['material', 'distillation'] }),
        qc.invalidateQueries({ queryKey: ['material', 'folder-distillation'] }),
      ])
      if (res.queued_jobs === 0 && (res.already_queued_jobs ?? 0) > 0) {
        toast.info(tr('升级任务已在后台队列中，无需重复点击'))
      } else {
        toast.info(tr('已加入后台重蒸队列，手动修改的内容会自动保留'))
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('触发重蒸失败，请稍后重试')))
    } finally {
      setSubmitting(false)
    }
  }

  const handleDismiss = () => {
    writeUpgradeDismissed(version)
    setDismissedVersion(version)
    setPopoverOpen(false)
  }

  if (variant === 'header-pill') {
    const previewItems = (status.materials ?? []).slice(0, 4)
    const remainingPreviewCount = Math.max(0, status.legacy_material_count - previewItems.length)
    const liveHeaderTitle = showBatchLive ? tr('后台蒸馏总进度') : tr('全库升级总进度')
    const liveStatusMeta =
      liveRunningCount > 0
        ? trf('进行中 {0} · 排队 {1}', [liveRunningCount, liveQueuedCount])
        : trf('排队 {0} 项', [
            Math.max(
              liveQueuedCount,
              showBatchLive ? batchRunningCount + batchQueuedCount : status.queued_or_running_count,
            ),
          ])

    const pillLabel = busy
      ? totalJobs > 1
        ? trf('总 {0}/{1}', [completedJobs, totalJobs])
        : tr('升级中')
      : showBatchLive
        ? liveTotalJobs > 1
          ? trf('蒸馏 {0}/{1}', [liveCompletedJobs, liveTotalJobs])
          : tr('蒸馏中')
        : status.legacy_material_count > 0
          ? trf('升级 {0}', [status.legacy_material_count])
          : tr('可升级')

    const pillTitle = busy
      ? totalJobs > 0
        ? trf('全库升级总进度：已完成 {0}/{1} 项（{2}%），点击查看详情', [completedJobs, totalJobs, pct])
        : tr('正在后台升级蒸馏，点击查看详情')
      : showBatchLive
        ? liveTotalJobs > 0
          ? trf('后台蒸馏总进度：已完成 {0}/{1} 项（{2}%），点击查看详情', [
              liveCompletedJobs,
              liveTotalJobs,
              pct,
            ])
          : tr('正在后台知识蒸馏，点击查看详情')
        : `${scopeText} · ${trf('预估约 {0} Token', [formattedTotal])}`

    const popoverNode =
      popoverOpen && typeof document !== 'undefined'
        ? createPortal(
            <div
              ref={popoverRef}
              className={`${s.upgradePopover} ${s.upgradeHeaderPopover}`}
              style={
                popoverPos
                  ? { top: popoverPos.top, left: popoverPos.left, width: popoverPos.width }
                  : undefined
              }
              role="dialog"
              aria-label={isLiveHeader ? liveHeaderTitle : tr('蒸馏引擎升级')}
            >
              <div className={s.upgradePopoverHead}>
                <div className={s.upgradePopoverTitleRow}>
                  <span
                    className={s.upgradeMedallion}
                    data-tone={isLiveHeader ? 'live' : 'evidence'}
                    aria-hidden
                  >
                    {isLiveHeader ? (
                      <Loader2 size={13} strokeWidth={1.7} className={s.spin} />
                    ) : (
                      <Sparkles size={13} strokeWidth={1.5} />
                    )}
                  </span>
                  <div className={s.upgradePopoverTitleBlock}>
                    <span className={s.upgradePopoverTitle}>
                      {isLiveHeader ? liveHeaderTitle : tr('蒸馏引擎升级')}
                    </span>
                    <span className={`${s.upgradePopoverSubtitle} mx-num`}>
                      {isLiveHeader && liveTotalJobs > 0
                        ? trf('已完成 {0} / {1} 项', [liveCompletedJobs, liveTotalJobs])
                        : extraFolderText
                          ? `${scopeText} · ${extraFolderText}`
                          : scopeText}
                    </span>
                  </div>
                </div>
                <button
                  type="button"
                  className={s.upgradeCloseBtn}
                  onClick={() => setPopoverOpen(false)}
                  aria-label={tr('收起升级详情')}
                >
                  <X size={13} strokeWidth={1.6} aria-hidden />
                </button>
              </div>

              {isLiveHeader ? (
                <div className={s.upgradePopoverBody}>
                  <div className={s.upgradePopoverProgressRow}>
                    <div
                      className={s.track}
                      role="progressbar"
                      aria-label={liveHeaderTitle}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={pct}
                    >
                      <div
                        className={s.fill}
                        data-tone="active"
                        data-active="true"
                        style={{ width: `${Math.max(pct, 8)}%` }}
                      />
                    </div>
                    <span className={`${s.upgradePopoverPct} mx-num`}>{pct}%</span>
                  </div>

                  <div className={s.upgradeStatGrid}>
                    <div className={s.upgradeStatCell}>
                      <span className={s.upgradeStatLabel}>{tr('已完成')}</span>
                      <span className={`${s.upgradeStatValue} mx-num`}>
                        {liveTotalJobs > 0 ? `${liveCompletedJobs}/${liveTotalJobs}` : '0'}
                      </span>
                    </div>
                    <div className={s.upgradeStatCell}>
                      <span className={s.upgradeStatLabel}>{tr('当前状态')}</span>
                      <span className={`${s.upgradeStatValue} mx-num`}>{liveStatusMeta}</span>
                    </div>
                  </div>

                  {liveActiveTitles.length > 0 && (
                    <div className={s.upgradeActiveBox}>
                      {liveActiveTitles.slice(0, 2).map((title, idx) => (
                        <div key={`${title}-${idx}`} className={s.upgradeActiveItem}>
                          <Loader2
                            size={11}
                            strokeWidth={1.8}
                            className={`${s.spin} ${s.upgradeDockLiveIcon}`}
                            aria-hidden
                          />
                          <span className={s.upgradeActiveTitle}>{shortLeafTitle(title)}</span>
                        </div>
                      ))}
                    </div>
                  )}

                  <DistillationConcurrencyBar compact />

                  <p className={s.upgradePopoverHint}>
                    {tr('离开此页也会在后台继续运行，完成后自动刷新')}
                  </p>

                  <div className={s.upgradePopoverFoot}>
                    <button
                      type="button"
                      className={`${s.upgradePrimaryBtn} ${s.upgradePopoverPrimary}`}
                      disabled
                    >
                      <Loader2 size={12} strokeWidth={1.7} className={s.spin} aria-hidden />
                      <span className="mx-num">
                        {showBatchLive
                          ? trf('蒸馏进行中 {0}%', [pct])
                          : trf('升级进行中 {0}%', [pct])}
                      </span>
                    </button>
                  </div>
                </div>
              ) : (
                <div className={s.upgradePopoverBody}>
                  <div className={s.upgradeStatGrid}>
                    <div className={s.upgradeStatCell}>
                      <span className={s.upgradeStatLabel}>{tr('待升级')}</span>
                      <span className={`${s.upgradeStatValue} mx-num`}>{scopeText}</span>
                    </div>
                    <div className={s.upgradeStatCell} title={tokenTooltip}>
                      <span className={s.upgradeStatLabel}>{tr('预估消耗')}</span>
                      <span className={`${s.upgradeStatValue} mx-num`}>
                        {trf('约 {0} Token', [formattedTotal])}
                      </span>
                    </div>
                  </div>

                  {protectedText && (
                    <div className={s.upgradeProtectedRow}>
                      <ShieldCheck size={12} strokeWidth={1.6} aria-hidden />
                      <span className="mx-num">{protectedText}</span>
                    </div>
                  )}

                  {(status.recent_failed_count ?? 0) > 0 && status.last_failure_reason && (
                    <div className={s.upgradeFailureNotice} role="alert">
                      <span>{trf('上次升级未成功：{0}', [status.last_failure_reason])}</span>
                    </div>
                  )}

                  {previewItems.length > 0 && (
                    <ul className={s.upgradePreviewList}>
                      {previewItems.map(item => (
                        <li key={item.material_id} className={s.upgradePreviewItem}>
                          <span className={s.upgradePreviewTitle}>
                            {shortLeafTitle(item.title)}
                          </span>
                          <span className={`${s.upgradePreviewTokens} mx-num`}>
                            ~{formatEstimatedTokens(item.estimated_total_tokens)}
                          </span>
                        </li>
                      ))}
                      {remainingPreviewCount > 0 && (
                        <li className={s.upgradePreviewMore}>
                          {trf('其余 {0} 份资料', [remainingPreviewCount])}
                        </li>
                      )}
                    </ul>
                  )}

                  <div className={s.upgradePopoverFoot}>
                    <button
                      type="button"
                      className={s.upgradeGhostBtn}
                      onClick={handleDismiss}
                    >
                      {tr('暂不提示')}
                    </button>
                    <button
                      type="button"
                      className={`${s.upgradePrimaryBtn} ${s.upgradePopoverPrimary}`}
                      disabled={busy}
                      onClick={() => void handleUpgradeAll()}
                    >
                      <RotateCw size={12} strokeWidth={1.7} aria-hidden />
                      <span>{tr('一键全部重蒸')}</span>
                    </button>
                  </div>
                </div>
              )}
            </div>,
            document.body,
          )
        : null

    return (
      <>
        <button
          ref={triggerRef}
          type="button"
          className={className ? `${s.upgradeHeaderPill} ${className}` : s.upgradeHeaderPill}
          data-state={isLiveHeader ? 'upgrading' : 'available'}
          data-open={popoverOpen ? 'true' : undefined}
          aria-expanded={popoverOpen}
          aria-haspopup="dialog"
          aria-label={showBatchLive ? tr('后台蒸馏总进度') : tr('蒸馏引擎升级提示')}
          title={pillTitle}
          onClick={() => setPopoverOpen(v => !v)}
        >
          {isLiveHeader ? (
            <Loader2 size={11} strokeWidth={1.8} className={s.spin} aria-hidden />
          ) : (
            <Sparkles size={11} strokeWidth={1.65} aria-hidden />
          )}
          <span className="mx-num">{pillLabel}</span>
        </button>
        {popoverNode}
      </>
    )
  }

  if (variant === 'sidebar-dock') {
    const previewItems = (status.materials ?? []).slice(0, 4)
    const remainingPreviewCount = Math.max(0, status.legacy_material_count - previewItems.length)

    return (
      <div
        ref={dockRef}
        className={className ? `${s.upgradeDockRoot} ${className}` : s.upgradeDockRoot}
        role="region"
        aria-label={tr('蒸馏引擎升级提示')}
      >
        <button
          type="button"
          className={s.upgradeDockBtn}
          data-state="available"
          data-open={popoverOpen ? 'true' : undefined}
          aria-expanded={popoverOpen}
          aria-haspopup="dialog"
          onClick={() => setPopoverOpen(v => !v)}
        >
          <span className={s.upgradeDockTop}>
            <span className={s.upgradeDockLead}>
              <span className={s.upgradeDockMedallion} aria-hidden>
                <Sparkles size={11} strokeWidth={1.6} />
              </span>
              <span className={s.upgradeDockTitle}>{tr('蒸馏可升级')}</span>
            </span>
            <span className={s.upgradeDockRight}>
              <span className={`${s.upgradeDockBadge} mx-num`}>{compactCountBadge}</span>
              <ChevronRight
                size={12}
                strokeWidth={1.6}
                className={s.upgradeDockChevron}
                aria-hidden
              />
            </span>
          </span>

          <span className={`${s.upgradeDockSub} mx-num`} title={tokenTooltip}>
            {trf('预估约 {0} Token', [formattedTotal])}
          </span>
        </button>

        {popoverOpen && (
          <div
            className={s.upgradePopover}
            role="dialog"
            aria-label={tr('蒸馏引擎升级')}
          >
            <div className={s.upgradePopoverHead}>
              <div className={s.upgradePopoverTitleRow}>
                <span
                  className={s.upgradeMedallion}
                  data-tone="evidence"
                  aria-hidden
                >
                  <Sparkles size={13} strokeWidth={1.5} />
                </span>
                <div className={s.upgradePopoverTitleBlock}>
                  <span className={s.upgradePopoverTitle}>{tr('蒸馏引擎升级')}</span>
                  <span className={`${s.upgradePopoverSubtitle} mx-num`}>
                    {extraFolderText ? `${scopeText} · ${extraFolderText}` : scopeText}
                  </span>
                </div>
              </div>
              <button
                type="button"
                className={s.upgradeCloseBtn}
                onClick={() => setPopoverOpen(false)}
                aria-label={tr('收起升级详情')}
              >
                <X size={13} strokeWidth={1.6} aria-hidden />
              </button>
            </div>

            <div className={s.upgradePopoverBody}>
              <div className={s.upgradeStatGrid}>
                <div className={s.upgradeStatCell}>
                  <span className={s.upgradeStatLabel}>{tr('待升级')}</span>
                  <span className={`${s.upgradeStatValue} mx-num`}>{scopeText}</span>
                </div>
                <div className={s.upgradeStatCell} title={tokenTooltip}>
                  <span className={s.upgradeStatLabel}>{tr('预估消耗')}</span>
                  <span className={`${s.upgradeStatValue} mx-num`}>
                    {trf('约 {0} Token', [formattedTotal])}
                  </span>
                </div>
              </div>

              {protectedText && (
                <div className={s.upgradeProtectedRow}>
                  <ShieldCheck size={12} strokeWidth={1.6} aria-hidden />
                  <span className="mx-num">{protectedText}</span>
                </div>
              )}

              {previewItems.length > 0 && (
                <ul className={s.upgradePreviewList}>
                  {previewItems.map(item => (
                    <li key={item.material_id} className={s.upgradePreviewItem}>
                      <span className={s.upgradePreviewTitle}>
                        {shortLeafTitle(item.title)}
                      </span>
                      <span className={`${s.upgradePreviewTokens} mx-num`}>
                        ~{formatEstimatedTokens(item.estimated_total_tokens)}
                      </span>
                    </li>
                  ))}
                  {remainingPreviewCount > 0 && (
                    <li className={s.upgradePreviewMore}>
                      {trf('其余 {0} 份资料', [remainingPreviewCount])}
                    </li>
                  )}
                </ul>
              )}

              <div className={s.upgradePopoverFoot}>
                <button
                  type="button"
                  className={s.upgradeGhostBtn}
                  onClick={handleDismiss}
                >
                  {tr('暂不提示')}
                </button>
                <button
                  type="button"
                  className={`${s.upgradePrimaryBtn} ${s.upgradePopoverPrimary}`}
                  disabled={busy}
                  onClick={() => void handleUpgradeAll()}
                >
                  <RotateCw size={12} strokeWidth={1.7} aria-hidden />
                  <span>{tr('一键全部重蒸')}</span>
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    )
  }

  const card = (
    <div
      className={className ? `${s.upgradeBanner} ${className}` : s.upgradeBanner}
      role="region"
      aria-label={tr('蒸馏引擎升级提示')}
    >
      <div className={s.upgradeLead}>
        <span className={s.upgradeMedallion} aria-hidden>
          {busy ? <Loader2 size={14} strokeWidth={1.6} className={s.spin} /> : <Sparkles size={14} strokeWidth={1.5} />}
        </span>
        <div className={s.upgradeCopy}>
          <span className={s.upgradeTitle}>{busy ? tr('蒸馏升级中') : tr('蒸馏机制已升级')}</span>
          <span className={s.upgradeDot} aria-hidden>·</span>
          <span className={`${s.upgradeMeta} mx-num`}>
            {busy && totalJobs > 0
              ? trf('已完成 {0} / {1} 项', [completedJobs, totalJobs])
              : scopeText}
          </span>
          {!busy && extraFolderText && (
            <>
              <span className={s.upgradeDot} aria-hidden>·</span>
              <span className={`${s.upgradeMeta} mx-num`}>{extraFolderText}</span>
            </>
          )}
          {!busy && protectedText && (
            <>
              <span className={s.upgradeDot} aria-hidden>·</span>
              <span className={`${s.upgradeProtected} mx-num`}>{protectedText}</span>
            </>
          )}
        </div>
      </div>

      <div className={s.upgradeActions}>
        {busy ? (
          <span className={`${s.upgradeTokenPill} mx-num`}>{pct}%</span>
        ) : (
          <span
            className={`${s.upgradeTokenPill} mx-num`}
            title={tokenTooltip}
          >
            {trf('预估约 {0} Token', [formattedTotal])}
          </span>
        )}
        <button
          type="button"
          className={s.upgradePrimaryBtn}
          disabled={busy}
          onClick={() => void handleUpgradeAll()}
        >
          {busy ? (
            <Loader2 size={12} strokeWidth={1.7} className={s.spin} aria-hidden />
          ) : (
            <RotateCw size={12} strokeWidth={1.7} aria-hidden />
          )}
          <span>{busy ? trf('升级中 {0}%', [pct]) : tr('一键全部重蒸')}</span>
        </button>
        {!busy && (
          <button
            type="button"
            className={s.upgradeCloseBtn}
            onClick={handleDismiss}
            aria-label={tr('暂不提示蒸馏升级')}
            title={tr('本次会话暂不提示')}
          >
            <X size={13} strokeWidth={1.6} aria-hidden />
          </button>
        )}
      </div>
    </div>
  )

  if (variant === 'inline') return card
  return <div className={s.upgradeBannerHost}>{card}</div>
}

export function useMaterialDistillation(materialId: number | null | undefined) {
  const validId = typeof materialId === 'number' && materialId > 0 ? materialId : null
  return useQuery<MaterialDistillationOverview | null>({
    queryKey: ['material', 'distillation', validId],
    enabled: validId !== null && typeof getMaterialDistillation === 'function',
    queryFn: async () => {
      if (validId === null || typeof getMaterialDistillation !== 'function') return null
      return getMaterialDistillation(validId)
    },
    staleTime: 10_000,
    refetchInterval: query =>
      query.state.data?.progress?.is_active || query.state.data?.upgrade_info?.is_upgrading
        ? 3_000
        : false,
  })
}

export function useFolderDistillation(folderPath: string | null | undefined) {
  const validPath = typeof folderPath === 'string' && folderPath.trim().length > 0 ? folderPath.trim() : null
  return useQuery<FolderDistillationOverview | null>({
    queryKey: ['material', 'folder-distillation', validPath],
    enabled: validPath !== null && typeof getFolderDistillation === 'function',
    queryFn: async () => {
      if (validPath === null || typeof getFolderDistillation !== 'function') return null
      return getFolderDistillation(validPath)
    },
    staleTime: 10_000,
    refetchInterval: query => (query.state.data?.progress?.is_active ? 4_000 : false),
  })
}

function statusTone(status: string): 'done' | 'active' | 'warn' | 'idle' {
  if (status === 'completed') return 'done'
  if (status === 'running' || status === 'queued' || status === 'queued_priority') return 'active'
  if (status === 'failed' || status === 'needs_review' || status === 'scanned' || status === 'scanned_only') return 'warn'
  return 'idle'
}

function statusBadgeText(status: string, isUpgrading = false): string {
  if (isUpgrading) {
    if (status === 'running') return tr('升级蒸馏中')
    if (status === 'queued' || status === 'queued_priority') return tr('升级排队中')
  }
  switch (status) {
    case 'completed':
      return tr('已完成')
    case 'running':
      return tr('蒸馏中')
    case 'queued_priority':
      return tr('优先排队')
    case 'queued':
      return tr('排队中')
    case 'partial':
      return tr('部分完成')
    case 'needs_review':
      return tr('待核对')
    case 'failed':
      return tr('未完成')
    case 'scanned':
    case 'scanned_only':
      return tr('纯扫描页')
    case 'skipped_low_value':
      return tr('已自动跳过')
    case 'cancelled':
      return tr('已取消')
    case 'disabled':
      return tr('已停用')
    default:
      return tr('未开始')
  }
}

function StatusIcon({ status, size = 13 }: { status: string; size?: number }) {
  if (status === 'completed') return <CheckCircle2 size={size} strokeWidth={1.7} aria-hidden />
  if (status === 'running') return <Loader2 size={size} strokeWidth={1.7} className={s.spin} aria-hidden />
  if (status === 'queued' || status === 'queued_priority') return <Clock3 size={size} strokeWidth={1.7} aria-hidden />
  return <Sparkles size={size} strokeWidth={1.6} aria-hidden />
}

interface MentalModelItem {
  name?: string
  mechanism?: string
  when_to_use?: string
  pitfalls?: string[]
}

interface ConceptCardItem {
  title?: string
  requires?: string[]
  supports?: string
  does_not_establish?: string[]
  counterexample?: { text?: string; origin?: string } | null
}

interface ResolvedDifficultyProfile {
  tier: DistillationDifficultyTier | null
  concept_depth?: string
  exercise_difficulty?: string
  audience_hint?: string
}

function normalizeDifficultyTier(raw: unknown): DistillationDifficultyTier | null {
  if (raw === 'foundation' || raw === 'intermediate' || raw === 'advanced' || raw === 'mixed') {
    return raw
  }
  return null
}

export function difficultyTierLabel(tier: DistillationDifficultyTier): string {
  switch (tier) {
    case 'foundation':
      return tr('基础入门')
    case 'intermediate':
      return tr('中阶进阶')
    case 'advanced':
      return tr('拔高拓展')
    case 'mixed':
      return tr('阶梯综合')
  }
}

function parseDifficultyProfile(raw: unknown): ResolvedDifficultyProfile | null {
  if (!raw || typeof raw !== 'object') return null
  const obj = raw as Record<string, unknown>
  const tier = normalizeDifficultyTier(obj.tier)
  const concept_depth = typeof obj.concept_depth === 'string' ? obj.concept_depth.trim() : ''
  const exercise_difficulty = typeof obj.exercise_difficulty === 'string' ? obj.exercise_difficulty.trim() : ''
  const audience_hint = typeof obj.audience_hint === 'string' ? obj.audience_hint.trim() : ''
  if (!tier && !concept_depth && !exercise_difficulty && !audience_hint) return null
  return {
    tier,
    ...(concept_depth ? { concept_depth } : {}),
    ...(exercise_difficulty ? { exercise_difficulty } : {}),
    ...(audience_hint ? { audience_hint } : {}),
  }
}

function resolveMaterialDifficultyProfile(
  overview?: MaterialDistillationOverview | null,
): ResolvedDifficultyProfile | null {
  if (!overview) return null
  const bookObj = (overview.book ?? null) as Record<string, unknown> | null
  const bookPayload = (bookObj?.payload ?? null) as Record<string, unknown> | null
  const docObj = (overview.document ?? null) as Record<string, unknown> | null
  const docPayload = (docObj?.payload ?? null) as Record<string, unknown> | null
  const examObj = (overview.exam ?? null) as Record<string, unknown> | null
  const examPayload = (examObj?.payload ?? null) as Record<string, unknown> | null

  const candidates = [
    overview.difficulty_profile,
    overview.book_skeleton?.difficulty_profile,
    overview.document_skeleton?.difficulty_profile,
    bookObj?.difficulty_profile,
    bookPayload?.difficulty_profile,
    docObj?.difficulty_profile,
    docPayload?.difficulty_profile,
    examPayload?.difficulty_profile,
  ]
  for (const candidate of candidates) {
    const parsed = parseDifficultyProfile(candidate)
    if (parsed) return parsed
  }
  return null
}

function resolveCollectionMode(overview: FolderDistillationOverview): FolderCollectionMode | null {
  const folderPayload = (overview.folder?.payload as Record<string, unknown> | undefined) ?? {}
  const raw = overview.folder_synthesis?.collection_mode ?? folderPayload.collection_mode
  if (raw === 'sequential_chapters' || raw === 'parallel_multi_source' || raw === 'mixed') {
    return raw
  }
  return null
}

function collectionModeLabel(mode: FolderCollectionMode | null): string | null {
  if (mode === 'parallel_multi_source') return tr('多书互补合集')
  if (mode === 'mixed') return tr('多源混合合集')
  return null
}

function RouterMaterialJumpButton({
  to,
  className,
  title,
  children,
}: {
  to: string
  className?: string
  title?: string
  children: ReactNode
}) {
  const navigate = useNavigate()
  return (
    <button
      type="button"
      className={className}
      title={title}
      onClick={() => navigate(to)}
    >
      {children}
    </button>
  )
}

function MaterialJumpLink({
  materialId,
  chapterId,
  className,
  title,
  children,
}: {
  materialId: number
  chapterId?: number | null
  className?: string
  title?: string
  children: ReactNode
}) {
  const inRouter = useInRouterContext()
  const hasValidMaterial = Number.isFinite(materialId) && materialId > 0
  if (!hasValidMaterial) {
    return <span className={className}>{children}</span>
  }
  const hasChapter = typeof chapterId === 'number' && Number.isFinite(chapterId) && chapterId > 0
  const to = hasChapter ? `/materials?id=${materialId}&chapter=${chapterId}` : `/materials?id=${materialId}`
  const tooltip = title || tr('打开资料')
  if (inRouter) {
    return (
      <RouterMaterialJumpButton to={to} className={className} title={tooltip}>
        {children}
      </RouterMaterialJumpButton>
    )
  }
  return (
    <a href={to} className={className} title={tooltip}>
      {children}
    </a>
  )
}

function SkeletonPreviewDrawer({
  book,
  doc,
  exam,
  difficultyProfile,
  folderSynthesis,
}: {
  book?: Record<string, unknown> | null
  doc?: Record<string, unknown> | null
  exam?: Record<string, unknown> | null
  difficultyProfile?: ResolvedDifficultyProfile | null
  folderSynthesis?: FolderSynthesis | null
}) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const toggleSection = (key: string) => {
    setExpanded(prev => ({ ...prev, [key]: !prev[key] }))
  }

  const bookPayload = (book?.payload as Record<string, unknown> | undefined) ?? {}
  const docPayload = (doc?.payload as Record<string, unknown> | undefined) ?? {}
  const examPayload = (exam?.payload as Record<string, unknown> | undefined) ?? {}
  const synth = folderSynthesis ?? null

  const resolvedDifficulty =
    difficultyProfile
    ?? parseDifficultyProfile(book?.difficulty_profile)
    ?? parseDifficultyProfile(bookPayload.difficulty_profile)
    ?? parseDifficultyProfile(doc?.difficulty_profile)
    ?? parseDifficultyProfile(docPayload.difficulty_profile)
    ?? parseDifficultyProfile(examPayload.difficulty_profile)

  const summary =
    String(book?.summary_index ?? synth?.summary_index ?? doc?.summary_index ?? exam?.summary_index ?? '').trim()
  const mentalModels = Array.isArray(bookPayload.mental_models)
    ? (bookPayload.mental_models as MentalModelItem[])
    : Array.isArray(synth?.mental_models)
      ? (synth.mental_models as MentalModelItem[])
      : []
  const conceptChain = Array.isArray(bookPayload.concept_chain)
    ? (bookPayload.concept_chain as string[]).filter(Boolean)
    : Array.isArray(synth?.concept_chain)
      ? synth.concept_chain.filter(Boolean)
      : []
  const honestLimits = Array.isArray(bookPayload.honest_limits)
    ? (bookPayload.honest_limits as string[]).filter(Boolean)
    : Array.isArray(synth?.honest_limits)
      ? synth.honest_limits.filter(Boolean)
      : []
  const docConcepts = Array.isArray(docPayload.concepts)
    ? (docPayload.concepts as ConceptCardItem[])
    : []
  const heuristics = Array.isArray(examPayload.if_then_heuristics)
    ? (examPayload.if_then_heuristics as Array<{ trigger?: string; strategy?: string }>)
    : []
  const traps = Array.isArray(examPayload.examiner_traps)
    ? (examPayload.examiner_traps as string[]).filter(Boolean)
    : []

  const rawSourceProfiles = Array.isArray(synth?.source_profiles)
    ? synth.source_profiles
    : Array.isArray(bookPayload.source_profiles)
      ? (bookPayload.source_profiles as FolderSourceProfile[])
      : []
  const sourceProfiles = rawSourceProfiles.filter(
    (item): item is FolderSourceProfile => Boolean(item && typeof item === 'object' && item.title),
  )

  const rawTopicRouting = Array.isArray(synth?.topic_routing_map)
    ? synth.topic_routing_map
    : Array.isArray(bookPayload.topic_routing_map)
      ? (bookPayload.topic_routing_map as TopicRoutingEntry[])
      : []
  const topicRoutingMap = rawTopicRouting.filter(
    (item): item is TopicRoutingEntry =>
      Boolean(
        item
        && typeof item === 'object'
        && item.topic
        && Array.isArray(item.recommended_sources)
        && item.recommended_sources.length > 0,
      ),
  )

  const rawPerspectives = Array.isArray(synth?.perspectives_and_tensions)
    ? synth.perspectives_and_tensions
    : Array.isArray(bookPayload.perspectives_and_tensions)
      ? (bookPayload.perspectives_and_tensions as PerspectiveTension[])
      : []
  const perspectivesAndTensions = rawPerspectives.filter(
    (item): item is PerspectiveTension =>
      Boolean(
        item
        && typeof item === 'object'
        && item.topic
        && ((Array.isArray(item.viewpoints) && item.viewpoints.length > 0) || Boolean(item.synthesis)),
      ),
  )

  if (
    !summary
    && !resolvedDifficulty
    && !mentalModels.length
    && !docConcepts.length
    && !heuristics.length
    && !traps.length
    && !sourceProfiles.length
    && !topicRoutingMap.length
    && !perspectivesAndTensions.length
  ) {
    return null
  }

  const DEFAULT_CARDS_LIMIT = 6
  const DEFAULT_TRAPS_LIMIT = 5
  const DEFAULT_LIMITS_LIMIT = 4

  const visibleSourceProfiles = expanded.sourceProfiles
    ? sourceProfiles
    : sourceProfiles.slice(0, DEFAULT_CARDS_LIMIT)
  const visibleTopicRouting = expanded.topicRouting
    ? topicRoutingMap
    : topicRoutingMap.slice(0, DEFAULT_CARDS_LIMIT)
  const visiblePerspectives = expanded.perspectives
    ? perspectivesAndTensions
    : perspectivesAndTensions.slice(0, DEFAULT_CARDS_LIMIT)
  const visibleModels = expanded.mentalModels ? mentalModels : mentalModels.slice(0, DEFAULT_CARDS_LIMIT)
  const visibleChain = expanded.conceptChain ? conceptChain : conceptChain.slice(0, DEFAULT_CARDS_LIMIT)
  const visibleDocConcepts = expanded.docConcepts ? docConcepts : docConcepts.slice(0, DEFAULT_CARDS_LIMIT)
  const visibleHeuristics = expanded.heuristics ? heuristics : heuristics.slice(0, DEFAULT_CARDS_LIMIT)
  const visibleTraps = expanded.traps ? traps : traps.slice(0, DEFAULT_TRAPS_LIMIT)
  const visibleHonestLimits = expanded.honestLimits ? honestLimits : honestLimits.slice(0, DEFAULT_LIMITS_LIMIT)

  const renderExpandButton = (
    sectionKey: string,
    total: number,
    limit: number,
    unit: 'card' | 'item',
  ) => {
    if (total <= limit) return null
    const isExpanded = Boolean(expanded[sectionKey])
    const remaining = total - limit
    const label = isExpanded
      ? (unit === 'card'
        ? trf('收起（仅显示前 {0} 张）', [limit])
        : trf('收起（仅显示前 {0} 条）', [limit]))
      : (unit === 'card'
        ? trf('展开全部（还有 {0} 张，共 {1} 张）', [remaining, total])
        : trf('展开全部（还有 {0} 条，共 {1} 条）', [remaining, total]))
    return (
      <button
        type="button"
        className={s.drawerExpandBtn}
        aria-expanded={isExpanded}
        onClick={() => toggleSection(sectionKey)}
      >
        <span>{label}</span>
        {isExpanded ? <ChevronUp size={13} aria-hidden /> : <ChevronDown size={13} aria-hidden />}
      </button>
    )
  }

  return (
    <div className={s.drawer}>
      {summary && <p className={s.drawerSummary}>{summary}</p>}

      {resolvedDifficulty && (
        <div className={s.difficultyStrip} role="group" aria-label={tr('资料难度画像')}>
          <div className={s.difficultyStripHead}>
            <span className={s.difficultyStripLabel}>{tr('难度定位')}</span>
            {resolvedDifficulty.tier && (
              <span className={s.difficultyPill} data-tier={resolvedDifficulty.tier}>
                {difficultyTierLabel(resolvedDifficulty.tier)}
              </span>
            )}
          </div>
          {(resolvedDifficulty.concept_depth
            || resolvedDifficulty.exercise_difficulty
            || resolvedDifficulty.audience_hint) && (
            <div className={s.difficultyMetaList}>
              {resolvedDifficulty.concept_depth && (
                <span className={s.difficultyMetaItem}>
                  <span className={s.difficultyMetaKey}>{tr('概念深度')}</span>
                  <span>{resolvedDifficulty.concept_depth}</span>
                </span>
              )}
              {resolvedDifficulty.exercise_difficulty && (
                <span className={s.difficultyMetaItem}>
                  <span className={s.difficultyMetaKey}>{tr('习题难度')}</span>
                  <span>{resolvedDifficulty.exercise_difficulty}</span>
                </span>
              )}
              {resolvedDifficulty.audience_hint && (
                <span className={s.difficultyMetaItem}>
                  <span className={s.difficultyMetaKey}>{tr('适合人群')}</span>
                  <span>{resolvedDifficulty.audience_hint}</span>
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {sourceProfiles.length > 0 && (
        <>
          <div className={s.sectionHeader}>
            <span className={s.sectionLabel}>
              {tr('各资料难度与擅长画像')}
              <span className={s.sectionCount}>（{sourceProfiles.length}）</span>
            </span>
          </div>
          <div className={s.drawerGrid}>
            {visibleSourceProfiles.map((sp, idx) => {
              const tier = normalizeDifficultyTier(sp.difficulty_tier)
              const tags = (sp.style_tags ?? []).filter(Boolean)
              const strengths = (sp.strengths ?? []).filter(Boolean)
              const weakAreas = (sp.weak_or_brief_areas ?? []).filter(Boolean)
              return (
                <div key={`${sp.material_id}-${idx}`} className={s.sourceProfileCard}>
                  <div className={s.sourceCardHeader}>
                    <MaterialJumpLink
                      materialId={sp.material_id}
                      className={s.materialJumpLink}
                      title={tr('打开资料')}
                    >
                      <span className={s.materialJumpTitle}>{sp.title}</span>
                      {sp.material_id > 0 && (
                        <ArrowUpRight size={12} strokeWidth={1.6} className={s.materialJumpIcon} aria-hidden />
                      )}
                    </MaterialJumpLink>
                    {tier && (
                      <span className={s.difficultyPill} data-tier={tier}>
                        {difficultyTierLabel(tier)}
                      </span>
                    )}
                  </div>
                  {tags.length > 0 && (
                    <div className={s.styleTagRow}>
                      {tags.map((tag, tIdx) => (
                        <span key={tIdx} className={s.styleTag}>{tag}</span>
                      ))}
                    </div>
                  )}
                  {sp.difficulty_note && <p className={s.modelBody}>{sp.difficulty_note}</p>}
                  {strengths.length > 0 && (
                    <p className={s.modelMeta}>
                      <span className={s.metaKeyStrong}>{tr('擅长：')}</span>
                      {strengths.join('；')}
                    </p>
                  )}
                  {weakAreas.length > 0 && (
                    <p className={s.modelMeta}>
                      <span className={s.metaKeyMuted}>{tr('偏简略：')}</span>
                      {weakAreas.join('；')}
                    </p>
                  )}
                </div>
              )
            })}
          </div>
          {renderExpandButton('sourceProfiles', sourceProfiles.length, DEFAULT_CARDS_LIMIT, 'card')}
        </>
      )}

      {topicRoutingMap.length > 0 && (
        <>
          <div className={s.sectionHeader}>
            <span className={s.sectionLabel}>
              {tr('按知识点跨书择优路由')}
              <span className={s.sectionCount}>（{topicRoutingMap.length}）</span>
            </span>
          </div>
          <div className={s.routingGrid}>
            {visibleTopicRouting.map((entry, idx) => (
              <div key={`${entry.topic}-${idx}`} className={s.routingCard}>
                <span className={s.modelTitle}>{entry.topic}</span>
                <ol className={s.routingLadder}>
                  {entry.recommended_sources.map((rec, rIdx) => {
                    const tier = normalizeDifficultyTier(rec.difficulty_tier)
                    return (
                      <li key={`${rec.material_id}-${rec.chapter_id ?? 'all'}-${rIdx}`} className={s.routingStep}>
                        <div className={s.routingStepHead}>
                          {tier && (
                            <span className={s.difficultyPill} data-tier={tier}>
                              {difficultyTierLabel(tier)}
                            </span>
                          )}
                          <MaterialJumpLink
                            materialId={rec.material_id}
                            chapterId={rec.chapter_id}
                            className={s.materialJumpLink}
                            title={tr('打开资料')}
                          >
                            <span className={s.materialJumpTitle}>
                              {rec.title}
                              {rec.chapter_title && (
                                <span className={s.routingChapter}> · {rec.chapter_title}</span>
                              )}
                            </span>
                            {rec.material_id > 0 && (
                              <ArrowUpRight size={11} strokeWidth={1.6} className={s.materialJumpIcon} aria-hidden />
                            )}
                          </MaterialJumpLink>
                          {rec.best_for && (
                            <span className={s.routingBestFor}>{rec.best_for}</span>
                          )}
                        </div>
                        {rec.reason && <p className={s.routingReason}>{rec.reason}</p>}
                      </li>
                    )
                  })}
                </ol>
              </div>
            ))}
          </div>
          {renderExpandButton('topicRouting', topicRoutingMap.length, DEFAULT_CARDS_LIMIT, 'card')}
        </>
      )}

      {perspectivesAndTensions.length > 0 && (
        <>
          <div className={s.sectionHeader}>
            <span className={s.sectionLabel}>
              {tr('多书视角与口径对照')}
              <span className={s.sectionCount}>（{perspectivesAndTensions.length}）</span>
            </span>
          </div>
          <div className={s.routingGrid}>
            {visiblePerspectives.map((item, idx) => (
              <div key={`${item.topic}-${idx}`} className={s.tensionCard}>
                <span className={s.modelTitle}>{item.topic}</span>
                {(item.viewpoints?.length ?? 0) > 0 && (
                  <ul className={s.viewpointList}>
                    {item.viewpoints.map((vp, vIdx) => (
                      <li key={`${vp.material_id}-${vIdx}`} className={s.viewpointItem}>
                        <MaterialJumpLink
                          materialId={vp.material_id}
                          className={s.viewpointSourceLink}
                          title={tr('打开资料')}
                        >
                          <span>{vp.title}</span>
                        </MaterialJumpLink>
                        <span className={s.viewpointAngle}>{vp.angle}</span>
                      </li>
                    ))}
                  </ul>
                )}
                {item.synthesis && (
                  <p className={s.tensionSynthesis}>
                    <span className={s.tensionSynthesisLabel}>{tr('综合视角：')}</span>
                    <span>{item.synthesis}</span>
                  </p>
                )}
              </div>
            ))}
          </div>
          {renderExpandButton('perspectives', perspectivesAndTensions.length, DEFAULT_CARDS_LIMIT, 'card')}
        </>
      )}

      {mentalModels.length > 0 && (
        <>
          <div className={s.sectionHeader}>
            <span className={s.sectionLabel}>
              {tr('核心心智模型')}
              <span className={s.sectionCount}>（{mentalModels.length}）</span>
            </span>
          </div>
          <div className={s.drawerGrid}>
            {visibleModels.map((mm, idx) => (
              <div key={idx} className={s.modelCard}>
                <span className={s.modelTitle}>{mm.name}</span>
                {mm.mechanism && <p className={s.modelBody}>{mm.mechanism}</p>}
                {mm.when_to_use && (
                  <p className={s.modelMeta}>{tr('适用：')}{mm.when_to_use}</p>
                )}
                {(mm.pitfalls?.length ?? 0) > 0 && (
                  <p className={s.modelMeta}>{tr('常见误区：')}{mm.pitfalls!.join('；')}</p>
                )}
              </div>
            ))}
          </div>
          {renderExpandButton('mentalModels', mentalModels.length, DEFAULT_CARDS_LIMIT, 'card')}
        </>
      )}

      {conceptChain.length > 0 && (
        <>
          <div className={s.sectionHeader}>
            <span className={s.sectionLabel}>
              {tr('跨章因果主链')}
              <span className={s.sectionCount}>（{conceptChain.length}）</span>
            </span>
          </div>
          <ol className={s.chainList}>
            {visibleChain.map((c, idx) => (
              <li key={idx}>{c}</li>
            ))}
          </ol>
          {renderExpandButton('conceptChain', conceptChain.length, DEFAULT_CARDS_LIMIT, 'item')}
        </>
      )}

      {docConcepts.length > 0 && (
        <>
          <div className={s.sectionHeader}>
            <span className={s.sectionLabel}>
              {tr('已核验知识边界卡片')}
              <span className={s.sectionCount}>（{docConcepts.length}）</span>
            </span>
          </div>
          <div className={s.drawerGrid}>
            {visibleDocConcepts.map((c, idx) => (
              <div key={idx} className={s.modelCard}>
                <span className={s.modelTitle}>{c.title}</span>
                {c.supports && <p className={s.modelBody}>{c.supports}</p>}
                {(c.requires?.length ?? 0) > 0 && (
                  <p className={s.modelMeta}>{tr('必需前提：')}{c.requires!.join('、')}</p>
                )}
                {(c.does_not_establish?.length ?? 0) > 0 && (
                  <p className={s.modelMeta}>{tr('不可过度推断：')}{c.does_not_establish!.join('；')}</p>
                )}
              </div>
            ))}
          </div>
          {renderExpandButton('docConcepts', docConcepts.length, DEFAULT_CARDS_LIMIT, 'card')}
        </>
      )}

      {heuristics.length > 0 && (
        <>
          <div className={s.sectionHeader}>
            <span className={s.sectionLabel}>
              {tr('高频题眼与解法决策')}
              <span className={s.sectionCount}>（{heuristics.length}）</span>
            </span>
          </div>
          <ul className={s.chainList}>
            {visibleHeuristics.map((h, idx) => (
              <li key={idx}>
                <strong>{h.trigger}</strong> → {h.strategy}
              </li>
            ))}
          </ul>
          {renderExpandButton('heuristics', heuristics.length, DEFAULT_CARDS_LIMIT, 'item')}
        </>
      )}

      {traps.length > 0 && (
        <>
          <div className={s.sectionHeader}>
            <span className={s.sectionLabel}>
              {tr('高频命题陷阱')}
              <span className={s.sectionCount}>（{traps.length}）</span>
            </span>
          </div>
          <ul className={s.chainList}>
            {visibleTraps.map((t, idx) => (
              <li key={idx}>{t}</li>
            ))}
          </ul>
          {renderExpandButton('traps', traps.length, DEFAULT_TRAPS_LIMIT, 'item')}
        </>
      )}

      {honestLimits.length > 0 && (
        <>
          <div className={s.sectionHeader}>
            <span className={s.sectionLabel}>
              {tr('诚实边界（Honest Limits）')}
              <span className={s.sectionCount}>（{honestLimits.length}）</span>
            </span>
          </div>
          <ul className={s.chainList}>
            {visibleHonestLimits.map((lim, idx) => (
              <li key={idx}>{lim}</li>
            ))}
          </ul>
          {renderExpandButton('honestLimits', honestLimits.length, DEFAULT_LIMITS_LIMIT, 'item')}
        </>
      )}
    </div>
  )
}

export function DistillationTogglePill({
  materialId,
  data: externalData,
  expanded,
  onToggle,
}: {
  materialId: number
  data?: MaterialDistillationOverview | null
  expanded: boolean
  onToggle: () => void
}) {
  const query = useMaterialDistillation(externalData === undefined ? materialId : null)
  const overview = externalData !== undefined ? externalData : query.data
  const book = overview?.progress?.book
  const upgradeInfo = overview?.upgrade_info
  const isUpgrading = Boolean(
    upgradeInfo?.is_upgrading
    || (book?.is_upgrading && (book.status === 'running' || book.status === 'queued')),
  )
  const effectiveStatus = book ? (isUpgrading && book.status === 'completed' ? 'running' : book.status) : 'idle'
  const pillIsActive = effectiveStatus === 'running' || effectiveStatus === 'queued'
  const rawPillPct = book
    ? isUpgrading && book.status === 'completed' && typeof upgradeInfo?.upgrade_percent === 'number'
      ? upgradeInfo.upgrade_percent
      : book.percent
    : 0
  const pct = useMonotonicActivePercent(
    `pill:${materialId}:${book?.total_chapters ?? 0}`,
    rawPillPct,
    pillIsActive,
  )

  if (!book) return null
  const docRole = overview?.progress?.doc_role ?? 'textbook'
  if (
    docRole !== 'exam'
    && book.total_chapters === 0
    && book.scanned_chapters === 0
    && book.status === 'idle'
    && !book.can_trigger
    && !overview?.document
    && !overview?.book
  ) {
    return null
  }

  const tone = statusTone(effectiveStatus)
  const canShowUpgradeHint = Boolean(
    upgradeInfo?.has_legacy_upgrade
    && !isUpgrading
    && book.status !== 'running'
    && book.status !== 'queued'
    && book.status !== 'disabled',
  )
  const docConcepts = Array.isArray((overview?.document?.payload as { concepts?: unknown[] } | undefined)?.concepts)
    ? ((overview?.document?.payload as { concepts?: unknown[] }).concepts?.length ?? 0)
    : 0
  const label =
    effectiveStatus === 'running'
      ? isUpgrading
        ? trf('升级中 {0}%', [pct])
        : `${tr('蒸馏中')} ${pct}%`
      : effectiveStatus === 'queued'
        ? isUpgrading
          ? tr('升级排队中')
          : `${tr('排队中')} ${pct}%`
        : book.status === 'completed'
          ? (docConcepts > 0 ? trf('已蒸馏 · {0}卡', [docConcepts]) : tr('已蒸馏'))
          : book.status === 'disabled'
            ? tr('已停用蒸馏')
            : book.status === 'cancelled'
              ? tr('已取消蒸馏')
              : book.status === 'skipped_low_value'
                ? tr('无需蒸馏')
                : book.status === 'failed'
                  ? tr('蒸馏未完成')
                  : tr('知识蒸馏')

  return (
    <button
      type="button"
      className={s.togglePill}
      data-tone={tone}
      data-expanded={expanded || undefined}
      aria-expanded={expanded}
      onClick={onToggle}
      title={expanded ? tr('收起知识蒸馏面板') : tr('展开知识蒸馏状态与操作')}
    >
      <StatusIcon status={effectiveStatus} size={13} />
      <span>{label}</span>
      {canShowUpgradeHint && <span className={s.upgradeHintPill}>{tr('可升级')}</span>}
      {expanded ? <ChevronUp size={12} aria-hidden /> : <ChevronDown size={12} aria-hidden />}
    </button>
  )
}

export function BookDistillationBar({
  materialId,
  data: externalData,
  onCollapse,
  collapsibleByDefault = false,
}: {
  materialId: number
  data?: MaterialDistillationOverview | null
  onCollapse?: () => void
  /** When true (e.g. inside Overview tab), completed/idle bars tuck into a compact expandable chip by default. */
  collapsibleByDefault?: boolean
}) {
  const qc = useQueryClient()
  const query = useMaterialDistillation(externalData === undefined ? materialId : null)
  const overview = externalData !== undefined ? externalData : query.data
  const book: BookDistillationProgress | undefined = overview?.progress?.book
  const docRole = overview?.progress?.doc_role ?? 'textbook'
  const [triggering, setTriggering] = useState(false)
  const [upgrading, setUpgrading] = useState(false)
  const [localUpgradingPending, setLocalUpgradingPending] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [disabling, setDisabling] = useState(false)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [manualOpen, setManualOpen] = useState<boolean | null>(null)
  const [concBarDismissed, setConcBarDismissed] = useState(false)
  const wasUpgradingRef = useRef(false)

  const upgradeInfo = overview?.upgrade_info
  const bookStatus = book?.status ?? 'idle'
  const isActive = bookStatus === 'running' || bookStatus === 'queued'
  const concQuery = useDistillationConcurrency(isActive)
  const activeConcValue = concQuery.data?.effective_concurrency ?? DEFAULT_CONCURRENCY_SETTINGS.effective_concurrency
  const showConcBar = isActive && !concBarDismissed
  const serverUpgrading = Boolean(
    upgradeInfo?.is_upgrading || (book?.is_upgrading && isActive),
  )
  const isUpgradingNow = Boolean(upgrading || localUpgradingPending || serverUpgrading)

  // Reset optimistic pending flag when switching material.
  useEffect(() => {
    setLocalUpgradingPending(false)
    wasUpgradingRef.current = false
  }, [materialId])

  // Clear optimistic pending once backend confirms either live active state or upgrade complete.
  useEffect(() => {
    if (!localUpgradingPending) return
    if (isActive || serverUpgrading || !upgradeInfo?.has_legacy_upgrade) {
      setLocalUpgradingPending(false)
    }
  }, [localUpgradingPending, isActive, serverUpgrading, upgradeInfo?.has_legacy_upgrade])

  // Refresh workspace/graph cleanly when this material's upgrade completes.
  useEffect(() => {
    if (
      wasUpgradingRef.current
      && !isUpgradingNow
      && bookStatus === 'completed'
      && !upgradeInfo?.has_legacy_upgrade
    ) {
      void qc.invalidateQueries({ queryKey: ['material', 'workspace', materialId] })
      void qc.invalidateQueries({ queryKey: ['concepts', 'graph'] })
      void qc.invalidateQueries({ queryKey: ['distillation'] })
      toast.success(tr('新版蒸馏升级已完成'))
    }
    wasUpgradingRef.current = isUpgradingNow
  }, [isUpgradingNow, bookStatus, upgradeInfo?.has_legacy_upgrade, materialId, qc])

  const pct = useMonotonicActivePercent(
    `book:${materialId}:${book?.total_chapters ?? 0}`,
    book?.percent ?? 0,
    isActive,
  )

  if (!book) return null
  if (
    docRole !== 'exam'
    && book.total_chapters === 0
    && book.scanned_chapters === 0
    && book.status === 'idle'
    && !book.can_trigger
    && !overview?.document
    && !overview?.book
    && !upgradeInfo?.has_legacy_upgrade
  ) {
    return null
  }

  const tone = statusTone(book.status)
  const canShowMaterialUpgrade = Boolean(
    upgradeInfo?.has_legacy_upgrade
    && !isUpgradingNow
    && !isActive
    && book.status !== 'disabled',
  )
  const showPendingUpgradeStrip = Boolean(!isActive && isUpgradingNow)
  const isSingleDoc = docRole !== 'exam' && book.total_chapters === 0
  const difficultyProfile = resolveMaterialDifficultyProfile(overview)
  const hasSkeleton = Boolean(
    overview?.book
    || overview?.document
    || overview?.exam
    || overview?.book_skeleton
    || overview?.document_skeleton
    || difficultyProfile,
  )

  const handleTriggerBook = async () => {
    if (triggering || typeof triggerMaterialDistillation !== 'function') return
    setTriggering(true)
    try {
      const next = await triggerMaterialDistillation(materialId)
      qc.setQueryData(['material', 'distillation', materialId], next)
      toast.info(
        next.queued_count > 0
          ? trf('已加入后台蒸馏队列（共 {0} 项），完成后自动更新进度', [next.queued_count])
          : tr('蒸馏任务已在队列中，稍后将自动刷新进度'),
      )
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('触发蒸馏失败，请稍后重试')))
    } finally {
      setTriggering(false)
    }
  }

  const handleCancelBook = async () => {
    if (cancelling || typeof cancelMaterialDistillation !== 'function') return
    setCancelling(true)
    try {
      const next = await cancelMaterialDistillation(materialId)
      qc.setQueryData(['material', 'distillation', materialId], next)
      toast.info(tr('已取消后台蒸馏'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('取消蒸馏失败，请稍后重试')))
    } finally {
      setCancelling(false)
    }
  }

  const handleDisableBook = async () => {
    if (disabling || typeof disableMaterialDistillation !== 'function') return
    setDisabling(true)
    try {
      const next = await disableMaterialDistillation(materialId)
      qc.setQueryData(['material', 'distillation', materialId], next)
      setDrawerOpen(false)
      toast.info(tr('已停用本篇蒸馏结果，教练与出题不再引用'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('停用蒸馏结果失败，请稍后重试')))
    } finally {
      setDisabling(false)
    }
  }

  const handleUpgradeMaterial = async () => {
    if (isUpgradingNow || typeof triggerLegacyDistillationUpgrade !== 'function') return
    setUpgrading(true)
    setLocalUpgradingPending(true)
    try {
      const res = await triggerLegacyDistillationUpgrade(materialId)
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['material', 'distillation', materialId] }),
        qc.refetchQueries({ queryKey: ['material', 'distillation', materialId] }),
        qc.invalidateQueries({ queryKey: ['distillation'] }),
      ])
      if (res.queued_jobs === 0 && (res.already_queued_jobs ?? 0) > 0) {
        toast.info(tr('该资料已在后台升级队列中，无需重复点击'))
      } else {
        toast.info(tr('已加入后台重蒸队列，手动修改的内容会自动保留'))
      }
    } catch (err) {
      setLocalUpgradingPending(false)
      toast.error(getApiErrorMessage(err, tr('触发重蒸失败，请稍后重试')))
    } finally {
      setUpgrading(false)
    }
  }

  const countText =
    docRole === 'exam' || isSingleDoc
      ? `${pct}%`
      : book.total_chapters > 0
        ? `${book.distilled_chapters}/${book.total_chapters} ${tr('节')} · ${pct}%`
        : `${pct}%`

  const barTitle =
    docRole === 'exam'
      ? tr('试卷套路蒸馏进度')
      : tr('本篇知识蒸馏进度')

  const isOpen = collapsibleByDefault ? (manualOpen ?? isActive) : true
  if (collapsibleByDefault && !isOpen) {
    return (
      <div className={s.collapsedRow}>
        <button
          type="button"
          className={s.togglePill}
          data-tone={tone}
          aria-expanded={false}
          onClick={() => setManualOpen(true)}
        >
          <StatusIcon status={book.status} size={13} />
          <span>{book.label || barTitle}</span>
          {canShowMaterialUpgrade && <span className={s.upgradeHintPill}>{tr('可升级')}</span>}
          <ChevronDown size={12} aria-hidden />
        </button>
      </div>
    )
  }

  const canDisableResult = Boolean(
    !isActive
    && !isUpgradingNow
    && (book.status === 'completed' || overview?.document || overview?.book || overview?.exam),
  )

  return (
    <div className={s.bookCard} role="region" aria-label={barTitle}>
      <div className={s.headerRow}>
        <div className={s.titleGroup}>
          <StatusIcon status={book.status} size={15} />
          <span>{barTitle}</span>
          <span className={s.statusPill} data-tone={tone}>
            {statusBadgeText(book.status, Boolean(book.is_upgrading || upgradeInfo?.is_upgrading))}
          </span>
        </div>
        <div className={s.metaRight}>
          <span className={`${s.pctText} mx-num`}>{countText}</span>
          {hasSkeleton && (
            <button
              type="button"
              className={s.triggerBtn}
              onClick={() => setDrawerOpen(v => !v)}
            >
              {drawerOpen ? <ChevronUp size={12} aria-hidden /> : <ChevronDown size={12} aria-hidden />}
              <span>{drawerOpen ? tr('收起认知骨架') : tr('查看认知骨架')}</span>
            </button>
          )}
          {canDisableResult && (
            <button
              type="button"
              className={`${s.triggerBtn} ${s.cancelBtn}`}
              disabled={disabling}
              onClick={() => void handleDisableBook()}
              title={tr('停用并清除本篇蒸馏结果，让教练对话与出题不再引用')}
            >
              {disabling ? (
                <Loader2 size={12} className={s.spin} aria-hidden />
              ) : (
                <Ban size={11} strokeWidth={1.7} aria-hidden />
              )}
              <span>{tr('不用此结果')}</span>
            </button>
          )}
          {isActive && (
            <button
              type="button"
              className={s.concToggleBtn}
              data-open={showConcBar ? 'true' : undefined}
              aria-expanded={showConcBar}
              onClick={() => setConcBarDismissed(prev => !prev)}
              title={showConcBar ? tr('收起并发调节条') : tr('展开并发调节条（1–10 并发）')}
            >
              <SlidersHorizontal size={11} strokeWidth={1.7} aria-hidden />
              <span className="mx-num">{trf('并发 {0}', [activeConcValue])}</span>
            </button>
          )}
          {isActive && (
            <button
              type="button"
              className={`${s.triggerBtn} ${s.cancelBtn}`}
              disabled={cancelling}
              onClick={() => void handleCancelBook()}
              title={tr('停止当前排队或进行中的蒸馏任务')}
            >
              {cancelling ? (
                <Loader2 size={12} className={s.spin} aria-hidden />
              ) : (
                <X size={12} strokeWidth={1.8} aria-hidden />
              )}
              <span>{tr('取消')}</span>
            </button>
          )}
          {book.can_trigger && (
            <button
              type="button"
              className={s.triggerBtn}
              disabled={triggering}
              onClick={() => void handleTriggerBook()}
            >
              {triggering ? (
                <Loader2 size={12} className={s.spin} aria-hidden />
              ) : book.status === 'failed' || book.status === 'cancelled' || book.status === 'disabled' || Boolean(book.deferred_reason) ? (
                <RotateCw size={12} strokeWidth={1.6} aria-hidden />
              ) : (
                <Play size={11} strokeWidth={1.7} aria-hidden />
              )}
              <span>
                {book.deferred_reason
                  ? tr('立即重试')
                  : book.status === 'failed'
                    ? tr('重试蒸馏')
                    : book.status === 'cancelled' || book.status === 'disabled'
                      ? tr('重新蒸馏')
                      : book.status === 'skipped_low_value'
                        ? tr('仍要蒸馏')
                        : book.distilled_chapters > 0
                          ? tr('补全其余分节')
                          : tr('蒸馏本篇')}
              </span>
            </button>
          )}
          {(onCollapse || collapsibleByDefault) && (
            <button
              type="button"
              className={s.collapseBtn}
              onClick={() => {
                if (onCollapse) onCollapse()
                else setManualOpen(false)
              }}
              title={tr('收起面板')}
              aria-label={tr('收起面板')}
            >
              <ChevronUp size={13} aria-hidden />
            </button>
          )}
        </div>
      </div>

      <div
        className={s.track}
        role="progressbar"
        aria-label={barTitle}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
      >
        <div
          className={s.fill}
          data-tone={tone}
          data-active={isActive ? 'true' : undefined}
          style={{ width: `${Math.max(pct, isActive ? 8 : 0)}%` }}
        />
      </div>

      <div className={s.captionRow}>
        <span>{book.label}</span>
        {book.detail && <span>{book.detail}</span>}
      </div>

      {showConcBar && (
        <DistillationConcurrencyBar onClose={() => setConcBarDismissed(true)} />
      )}

      {showPendingUpgradeStrip && (
        <div
          className={s.materialUpgradeStrip}
          data-state="upgrading"
          aria-live="polite"
        >
          <div className={s.materialUpgradeInfo}>
            <Loader2 size={13} strokeWidth={1.7} className={`${s.spin} ${s.upgradeDockLiveIcon}`} aria-hidden />
            <span className={s.materialUpgradeText}>
              <span>
                {upgradeInfo?.is_upgrading && typeof upgradeInfo.upgrade_percent === 'number'
                  ? trf('升级中 {0}%', [Math.round(upgradeInfo.upgrade_percent)])
                  : tr('正在加入后台升级队列…')}
              </span>
              <span className={s.upgradeDot} aria-hidden>·</span>
              <span className={s.materialUpgradeProtected}>
                {tr('后台处理中 · 切页继续')}
              </span>
            </span>
          </div>
          <span className={s.upgradeLockedChip} aria-label={tr('已锁定防重复提交')}>
            <Clock3 size={11} strokeWidth={1.7} aria-hidden />
            <span>{tr('升级排队中')}</span>
          </span>
        </div>
      )}

      {canShowMaterialUpgrade && upgradeInfo && (
        <div className={s.materialUpgradeStrip}>
          <div className={s.materialUpgradeInfo}>
            <Sparkles size={13} strokeWidth={1.5} className={s.materialUpgradeIcon} aria-hidden />
            <span className={s.materialUpgradeText}>
              <span>{tr('发现新版蒸馏引擎')}</span>
              <span className={s.upgradeDot} aria-hidden>·</span>
              <span className="mx-num">
                {trf('预估约 {0} Token', [formatEstimatedTokens(upgradeInfo.estimated_total_tokens)])}
              </span>
              {upgradeInfo.protected_human_confirmed_count > 0 && (
                <>
                  <span className={s.upgradeDot} aria-hidden>·</span>
                  <span className={`${s.materialUpgradeProtected} mx-num`}>
                    {upgradeInfo.protected_human_confirmed_count === 1
                      ? tr('1 处手动修改将保留')
                      : trf('{0} 处手动修改将保留', [upgradeInfo.protected_human_confirmed_count])}
                  </span>
                </>
              )}
            </span>
          </div>
          <button
            type="button"
            className={s.upgradeCompactBtn}
            disabled={isUpgradingNow}
            onClick={() => void handleUpgradeMaterial()}
          >
            <RotateCw size={11} strokeWidth={1.7} aria-hidden />
            <span>{tr('升级此资料')}</span>
          </button>
        </div>
      )}

      {drawerOpen && hasSkeleton && (
        <SkeletonPreviewDrawer
          book={overview?.book ?? overview?.book_skeleton}
          doc={overview?.document ?? overview?.document_skeleton}
          exam={overview?.exam}
          difficultyProfile={difficultyProfile}
        />
      )}
    </div>
  )
}

export function FolderDistillationBar({
  folderPath,
  data: externalData,
}: {
  folderPath: string
  data?: FolderDistillationOverview | null
}) {
  const qc = useQueryClient()
  const query = useFolderDistillation(externalData === undefined ? folderPath : null)
  const overview = externalData !== undefined ? externalData : query.data
  const [triggering, setTriggering] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [drawerOpen, setDrawerOpen] = useState(false)

  if (!overview || overview.progress.total_materials === 0) return null

  const prog = overview.progress
  const tone = statusTone(prog.status)
  const isActive = prog.is_active
  const pct = Math.max(0, Math.min(100, Math.round(prog.percent)))
  const collectionMode = resolveCollectionMode(overview)
  const collectionBadge = collectionModeLabel(collectionMode)
  const hasSkeleton = Boolean(overview.folder || overview.folder_synthesis)

  const handleTrigger = async () => {
    if (triggering || typeof triggerFolderDistillation !== 'function') return
    setTriggering(true)
    try {
      const next = await triggerFolderDistillation(folderPath)
      qc.setQueryData(['material', 'folder-distillation', folderPath], next)
      toast.info(
        next.queued_count > 0
          ? trf('已将文件夹资料加入跨篇蒸馏队列（共 {0} 项）', [next.queued_count])
          : tr('文件夹蒸馏任务已在队列中，稍后自动刷新'),
      )
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('触发文件夹蒸馏失败')))
    } finally {
      setTriggering(false)
    }
  }

  const handleCancelFolder = async () => {
    if (cancelling || typeof cancelFolderDistillation !== 'function') return
    setCancelling(true)
    try {
      const next = await cancelFolderDistillation(folderPath)
      qc.setQueryData(['material', 'folder-distillation', folderPath], next)
      toast.info(tr('已取消文件夹后台蒸馏'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('取消文件夹蒸馏失败')))
    } finally {
      setCancelling(false)
    }
  }

  const handleExport = async () => {
    if (exporting || typeof exportFolderDistillationSkill !== 'function') return
    setExporting(true)
    try {
      const file = await exportFolderDistillationSkill(folderPath)
      toast.success(tr('已导出文件夹合集 Skill (SKILL.md)'), { description: file })
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('导出文件夹合集 Skill 失败')))
      void qc.invalidateQueries({ queryKey: ['material', 'folder-distillation', folderPath] })
    } finally {
      setExporting(false)
    }
  }

  return (
    <div className={s.bookCard} role="region" aria-label={tr('文件夹跨篇知识蒸馏进度')}>
      <div className={s.headerRow}>
        <div className={s.titleGroup}>
          <StatusIcon status={prog.status} size={15} />
          <span>{tr('文件夹跨篇知识蒸馏')}</span>
          <span className={s.statusPill} data-tone={tone}>
            {statusBadgeText(prog.status)}
          </span>
          {collectionBadge && (
            <span className={s.collectionModeBadge} data-mode={collectionMode ?? undefined}>
              {collectionBadge}
            </span>
          )}
        </div>
        <div className={s.metaRight}>
          <span className={`${s.pctText} mx-num`}>
            {prog.distilled_materials}/{prog.total_materials} {tr('份')} · {pct}%
          </span>
          {hasSkeleton && (
            <button
              type="button"
              className={s.triggerBtn}
              onClick={() => setDrawerOpen(v => !v)}
            >
              {drawerOpen ? <ChevronUp size={12} aria-hidden /> : <ChevronDown size={12} aria-hidden />}
              <span>{drawerOpen ? tr('收起跨篇骨架') : tr('查看跨篇心智模型')}</span>
            </button>
          )}
          {isActive && (
            <button
              type="button"
              className={`${s.triggerBtn} ${s.cancelBtn}`}
              disabled={cancelling}
              onClick={() => void handleCancelFolder()}
            >
              {cancelling ? <Loader2 size={12} className={s.spin} aria-hidden /> : <X size={12} strokeWidth={1.8} aria-hidden />}
              <span>{tr('取消')}</span>
            </button>
          )}
          {prog.can_trigger && (
            <button
              type="button"
              className={s.triggerBtn}
              disabled={triggering}
              onClick={() => void handleTrigger()}
            >
              {triggering ? <Loader2 size={12} className={s.spin} aria-hidden /> : <Play size={11} aria-hidden />}
              <span>{prog.distilled_materials > 0 ? tr('补全并汇聚骨架') : tr('开始跨篇蒸馏')}</span>
            </button>
          )}
          <button
            type="button"
            className={s.triggerBtn}
            disabled={exporting}
            onClick={() => void handleExport()}
          >
            {exporting ? <Loader2 size={12} className={s.spin} aria-hidden /> : <Download size={11} aria-hidden />}
            <span>{tr('导出合集 Skill')}</span>
          </button>
        </div>
      </div>

      <div
        className={s.track}
        role="progressbar"
        aria-label={tr('文件夹跨篇知识蒸馏进度')}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
      >
        <div
          className={s.fill}
          data-tone={tone}
          data-active={isActive ? 'true' : undefined}
          style={{ width: `${Math.max(pct, isActive ? 8 : 0)}%` }}
        />
      </div>

      <div className={s.captionRow}>
        <span>{prog.label}</span>
        {prog.detail && <span>{prog.detail}</span>}
      </div>

      {overview.materials.length > 0 && (
        <div className={s.memberPills}>
          {overview.materials.slice(0, 10).map(m => (
            <span
              key={m.material_id}
              className={s.memberChip}
              data-tone={m.status === 'completed' ? 'done' : undefined}
              title={m.summary_index || m.title}
            >
              <StatusIcon status={m.status} size={10} />
              <span>{m.title}</span>
            </span>
          ))}
        </div>
      )}

      {drawerOpen && hasSkeleton && (
        <SkeletonPreviewDrawer
          book={overview.folder as unknown as Record<string, unknown> | null}
          folderSynthesis={overview.folder_synthesis}
        />
      )}
    </div>
  )
}

export function ChapterDistillationBar({
  materialId,
  chapterId,
  variant = 'inline',
  data: externalData,
  showBookSummary = false,
}: {
  materialId: number
  chapterId: number
  variant?: 'inline' | 'card' | 'pill'
  data?: MaterialDistillationOverview | null
  showBookSummary?: boolean
}) {
  const qc = useQueryClient()
  const query = useMaterialDistillation(externalData === undefined ? materialId : null)
  const overview = externalData !== undefined ? externalData : query.data
  const chapter: ChapterDistillationProgress | undefined = overview?.progress?.chapters_by_id?.[String(chapterId)]
  const book: BookDistillationProgress | undefined = overview?.progress?.book
  const [triggering, setTriggering] = useState(false)
  const [cancelling, setCancelling] = useState(false)

  if (!chapter) return null

  const tone = statusTone(chapter.status)
  const isActive = chapter.status === 'running' || chapter.status === 'queued' || chapter.status === 'queued_priority'
  const pct = Math.max(0, Math.min(100, Math.round(chapter.percent)))

  const handleTriggerChapter = async () => {
    if (triggering || typeof triggerMaterialDistillation !== 'function') return
    setTriggering(true)
    try {
      const next = await triggerMaterialDistillation(materialId, chapterId)
      qc.setQueryData(['material', 'distillation', materialId], next)
      toast.info(tr('已将本章提到优先蒸馏队列，通常 10～20 秒完成'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('触发本章蒸馏失败，请稍后重试')))
    } finally {
      setTriggering(false)
    }
  }

  const handleCancelChapter = async () => {
    if (cancelling || typeof cancelMaterialDistillation !== 'function') return
    setCancelling(true)
    try {
      const next = await cancelMaterialDistillation(materialId, chapterId)
      qc.setQueryData(['material', 'distillation', materialId], next)
      toast.info(tr('已取消本章蒸馏'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('取消本章蒸馏失败，请稍后重试')))
    } finally {
      setCancelling(false)
    }
  }

  if (variant === 'pill') {
    const shortText =
      chapter.status === 'completed'
        ? tr('本章已蒸馏')
        : chapter.status === 'running'
          ? `${tr('本章蒸馏中')} ${pct}%`
          : chapter.status === 'queued_priority'
            ? tr('本章优先排队中')
            : chapter.status === 'queued'
              ? tr('本章排队中')
              : chapter.status === 'scanned'
                ? tr('扫描页待 OCR')
                : tr('本章待蒸馏')
    const tooltip = book && book.total_chapters > 0
      ? `${tr('本章')}：${chapter.label}｜${tr('本篇')}：${book.distilled_chapters}/${book.total_chapters} ${tr('节')}（${book.percent}%）`
      : `${tr('本章')}：${chapter.label}`

    return (
      <span className={s.pill} data-tone={tone} title={tooltip}>
        <StatusIcon status={chapter.status} size={11} />
        <span>{shortText}</span>
        <span
          className={s.trackXs}
          role="progressbar"
          aria-label={tr('本章知识蒸馏进度')}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
        >
          <span
            className={s.fill}
            data-tone={tone}
            data-active={isActive ? 'true' : undefined}
            style={{ width: `${Math.max(pct, isActive ? 16 : 0)}%`, display: 'block' }}
          />
        </span>
      </span>
    )
  }

  if (variant === 'card') {
    return (
      <div className={s.chapterCard} aria-label={tr('本章知识蒸馏进度')}>
        <div className={s.headerRow}>
          <div className={s.titleGroup}>
            <StatusIcon status={chapter.status} size={14} />
            <span>{tr('本章知识蒸馏进度')}</span>
            <span className={s.statusPill} data-tone={tone}>
              {statusBadgeText(chapter.status)}
            </span>
          </div>
          <div className={s.metaRight}>
            <span className={`${s.pctText} mx-num`}>{pct}%</span>
            {isActive && (
              <button
                type="button"
                className={`${s.triggerBtn} ${s.cancelBtn}`}
                disabled={cancelling}
                onClick={() => void handleCancelChapter()}
              >
                {cancelling ? <Loader2 size={11} className={s.spin} aria-hidden /> : <X size={11} strokeWidth={1.8} aria-hidden />}
                <span>{tr('取消')}</span>
              </button>
            )}
            {chapter.can_trigger && (
              <button
                type="button"
                className={s.triggerBtn}
                disabled={triggering}
                onClick={() => void handleTriggerChapter()}
              >
                {triggering ? (
                  <Loader2 size={11} className={s.spin} aria-hidden />
                ) : (
                  <Play size={10} strokeWidth={1.7} aria-hidden />
                )}
                <span>{chapter.status === 'queued' ? tr('插队优先蒸馏') : tr('优先蒸馏本章')}</span>
              </button>
            )}
          </div>
        </div>

        <div
          className={s.track}
          role="progressbar"
          aria-label={tr('本章知识蒸馏进度')}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
        >
          <div
            className={s.fill}
            data-tone={tone}
            data-active={isActive ? 'true' : undefined}
            style={{ width: `${Math.max(pct, isActive ? 10 : 0)}%` }}
          />
        </div>

        <div className={s.captionRow}>
          <span>{chapter.label}</span>
        </div>

        {showBookSummary && book && book.total_chapters > 0 && (
          <div className={s.bookSubLine}>
            <span>
              {tr('本篇进度')}：{book.distilled_chapters}/{book.total_chapters} {tr('节')}（
              <span className="mx-num">{book.percent}%</span>）
            </span>
            <span>{book.detail || book.label}</span>
          </div>
        )}
      </div>
    )
  }

  // Default: compact inline progress bar inside a book's chapter roadmap row
  return (
    <div className={s.inlineRow}>
      <span className={s.inlineLabel} data-tone={tone}>
        <StatusIcon status={chapter.status} size={12} />
        <span>{tr('本章蒸馏')}</span>
      </span>
      <div
        className={s.trackSm}
        role="progressbar"
        aria-label={trf('「{0}」蒸馏进度', [chapter.title])}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
      >
        <div
          className={s.fill}
          data-tone={tone}
          data-active={isActive ? 'true' : undefined}
          style={{ width: `${Math.max(pct, isActive ? 14 : 0)}%` }}
        />
      </div>
      <span className="mx-num">{pct}%</span>
      <span>{chapter.label}</span>
      {isActive && (
        <button
          type="button"
          className={`${s.triggerBtn} ${s.cancelBtn}`}
          disabled={cancelling}
          onClick={() => void handleCancelChapter()}
        >
          {cancelling ? <Loader2 size={11} className={s.spin} aria-hidden /> : <X size={11} strokeWidth={1.8} aria-hidden />}
          <span>{tr('取消')}</span>
        </button>
      )}
      {chapter.can_trigger && (
        <button
          type="button"
          className={s.triggerBtn}
          disabled={triggering}
          onClick={() => void handleTriggerChapter()}
        >
          {triggering ? (
            <Loader2 size={11} className={s.spin} aria-hidden />
          ) : (
            <Play size={10} strokeWidth={1.7} aria-hidden />
          )}
          <span>{chapter.status === 'queued' ? tr('优先蒸') : tr('蒸馏本章')}</span>
        </button>
      )}
    </div>
  )
}
