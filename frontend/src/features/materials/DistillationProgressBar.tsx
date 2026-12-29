import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock3,
  Download,
  Loader2,
  Play,
  RotateCw,
  Sparkles,
  X,
} from 'lucide-react'
import { getLocale, tr, trf } from '../../i18n'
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
  type DistillationUpgradeStatus,
  type FolderDistillationOverview,
  type MaterialDistillationOverview,
} from '../../services/materialApi'
import { toast } from '../../ui'
import s from './distillationProgress.module.css'

const UPGRADE_DISMISS_PREFIX = 'maieutor:dismiss-distill-upgrade:'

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

export function useDistillationUpgradeStatus() {
  return useQuery<DistillationUpgradeStatus | null>({
    queryKey: ['distillation', 'upgrade-status'],
    enabled: typeof getDistillationUpgradeStatus === 'function',
    retry: false,
    staleTime: 30_000,
    refetchInterval: query =>
      (query.state.data?.queued_or_running_count ?? 0) > 0 ? 5_000 : false,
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
  variant = 'page-strip',
  className,
}: {
  variant?: 'page-strip' | 'inline'
  className?: string
}) {
  const qc = useQueryClient()
  const query = useDistillationUpgradeStatus()
  const status = query.data
  const [submitting, setSubmitting] = useState(false)
  const [dismissedVersion, setDismissedVersion] = useState<string | null>(null)

  if (!status) return null
  const isQueued = status.queued_or_running_count > 0
  if (!status.has_legacy_upgrades && !isQueued) return null

  const version = status.current_version || 'current'
  if (dismissedVersion === version || readUpgradeDismissed(version)) return null

  const busy = submitting || isQueued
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
      if (res.queued_jobs > 0) {
        qc.setQueryData<DistillationUpgradeStatus | null>(
          ['distillation', 'upgrade-status'],
          prev =>
            prev
              ? {
                  ...prev,
                  queued_or_running_count: Math.max(prev.queued_or_running_count, res.queued_jobs),
                }
              : prev,
        )
      }
      await qc.invalidateQueries({ queryKey: ['distillation'] })
      await qc.invalidateQueries({ queryKey: ['material', 'distillation'] })
      await qc.invalidateQueries({ queryKey: ['material', 'folder-distillation'] })
      toast.info(tr('已加入后台重蒸队列，手动修改的内容会自动保留'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('触发重蒸失败，请稍后重试')))
    } finally {
      setSubmitting(false)
    }
  }

  const handleDismiss = () => {
    writeUpgradeDismissed(version)
    setDismissedVersion(version)
  }

  const card = (
    <div
      className={className ? `${s.upgradeBanner} ${className}` : s.upgradeBanner}
      role="region"
      aria-label={tr('蒸馏引擎升级提示')}
    >
      <div className={s.upgradeLead}>
        <span className={s.upgradeMedallion} aria-hidden>
          <Sparkles size={14} strokeWidth={1.5} />
        </span>
        <div className={s.upgradeCopy}>
          <span className={s.upgradeTitle}>{tr('蒸馏机制已升级')}</span>
          <span className={s.upgradeDot} aria-hidden>·</span>
          <span className={`${s.upgradeMeta} mx-num`}>{scopeText}</span>
          {extraFolderText && (
            <>
              <span className={s.upgradeDot} aria-hidden>·</span>
              <span className={`${s.upgradeMeta} mx-num`}>{extraFolderText}</span>
            </>
          )}
          {protectedText && (
            <>
              <span className={s.upgradeDot} aria-hidden>·</span>
              <span className={`${s.upgradeProtected} mx-num`}>{protectedText}</span>
            </>
          )}
        </div>
      </div>

      <div className={s.upgradeActions}>
        <span
          className={`${s.upgradeTokenPill} mx-num`}
          title={tokenTooltip}
        >
          {trf('预估约 {0} Token', [formattedTotal])}
        </span>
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
          <span>{busy ? tr('重蒸排队中…') : tr('一键全部重蒸')}</span>
        </button>
        <button
          type="button"
          className={s.upgradeCloseBtn}
          onClick={handleDismiss}
          aria-label={tr('暂不提示蒸馏升级')}
          title={tr('本次会话暂不提示')}
        >
          <X size={13} strokeWidth={1.6} aria-hidden />
        </button>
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
    refetchInterval: query => (query.state.data?.progress?.is_active ? 4_000 : false),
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

function statusBadgeText(status: string): string {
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

function SkeletonPreviewDrawer({
  book,
  doc,
  exam,
}: {
  book?: Record<string, unknown> | null
  doc?: Record<string, unknown> | null
  exam?: Record<string, unknown> | null
}) {
  const bookPayload = (book?.payload as Record<string, unknown> | undefined) ?? {}
  const docPayload = (doc?.payload as Record<string, unknown> | undefined) ?? {}
  const examPayload = (exam?.payload as Record<string, unknown> | undefined) ?? {}

  const summary =
    String(book?.summary_index ?? doc?.summary_index ?? exam?.summary_index ?? '').trim()
  const mentalModels = Array.isArray(bookPayload.mental_models)
    ? (bookPayload.mental_models as MentalModelItem[])
    : []
  const conceptChain = Array.isArray(bookPayload.concept_chain)
    ? (bookPayload.concept_chain as string[]).filter(Boolean)
    : []
  const honestLimits = Array.isArray(bookPayload.honest_limits)
    ? (bookPayload.honest_limits as string[]).filter(Boolean)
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

  if (!summary && !mentalModels.length && !docConcepts.length && !heuristics.length && !traps.length) {
    return null
  }

  return (
    <div className={s.drawer}>
      {summary && <p className={s.drawerSummary}>{summary}</p>}

      {mentalModels.length > 0 && (
        <>
          <span className={s.sectionLabel}>{tr('核心心智模型')}</span>
          <div className={s.drawerGrid}>
            {mentalModels.slice(0, 6).map((mm, idx) => (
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
        </>
      )}

      {conceptChain.length > 0 && (
        <>
          <span className={s.sectionLabel}>{tr('跨章因果主链')}</span>
          <ol className={s.chainList}>
            {conceptChain.slice(0, 6).map((c, idx) => (
              <li key={idx}>{c}</li>
            ))}
          </ol>
        </>
      )}

      {docConcepts.length > 0 && (
        <>
          <span className={s.sectionLabel}>{tr('已核验知识边界卡片')}</span>
          <div className={s.drawerGrid}>
            {docConcepts.slice(0, 6).map((c, idx) => (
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
        </>
      )}

      {heuristics.length > 0 && (
        <>
          <span className={s.sectionLabel}>{tr('高频题眼与解法决策')}</span>
          <ul className={s.chainList}>
            {heuristics.slice(0, 6).map((h, idx) => (
              <li key={idx}>
                <strong>{h.trigger}</strong> → {h.strategy}
              </li>
            ))}
          </ul>
        </>
      )}

      {traps.length > 0 && (
        <>
          <span className={s.sectionLabel}>{tr('高频命题陷阱')}</span>
          <ul className={s.chainList}>
            {traps.slice(0, 5).map((t, idx) => (
              <li key={idx}>{t}</li>
            ))}
          </ul>
        </>
      )}

      {honestLimits.length > 0 && (
        <>
          <span className={s.sectionLabel}>{tr('诚实边界（Honest Limits）')}</span>
          <ul className={s.chainList}>
            {honestLimits.slice(0, 4).map((lim, idx) => (
              <li key={idx}>{lim}</li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

export function DistillationTogglePill({
  materialId,
  expanded,
  onToggle,
}: {
  materialId: number
  expanded: boolean
  onToggle: () => void
}) {
  const query = useMaterialDistillation(materialId)
  const overview = query.data
  const book = overview?.progress?.book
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

  const tone = statusTone(book.status)
  const canShowUpgradeHint = Boolean(
    overview?.upgrade_info?.has_legacy_upgrade
    && book.status !== 'running'
    && book.status !== 'queued'
    && book.status !== 'disabled',
  )
  const pct = Math.max(0, Math.min(100, Math.round(book.percent)))
  const docConcepts = Array.isArray((overview?.document?.payload as { concepts?: unknown[] } | undefined)?.concepts)
    ? ((overview?.document?.payload as { concepts?: unknown[] }).concepts?.length ?? 0)
    : 0
  const label =
    book.status === 'completed'
      ? (docConcepts > 0 ? trf('已蒸馏 · {0}卡', [docConcepts]) : tr('已蒸馏'))
      : book.status === 'running'
        ? `${tr('蒸馏中')} ${pct}%`
        : book.status === 'queued'
          ? `${tr('排队中')} ${pct}%`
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
      <StatusIcon status={book.status} size={13} />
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
  const [cancelling, setCancelling] = useState(false)
  const [disabling, setDisabling] = useState(false)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [manualOpen, setManualOpen] = useState<boolean | null>(null)

  if (!book) return null
  const upgradeInfo = overview?.upgrade_info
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
  const isActive = book.status === 'running' || book.status === 'queued'
  const canShowMaterialUpgrade = Boolean(
    upgradeInfo?.has_legacy_upgrade
    && book.status !== 'running'
    && book.status !== 'queued'
    && book.status !== 'disabled',
  )
  const pct = Math.max(0, Math.min(100, Math.round(book.percent)))
  const isSingleDoc = docRole !== 'exam' && book.total_chapters === 0
  const hasSkeleton = Boolean(overview?.book || overview?.document || overview?.exam)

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
    if (upgrading || typeof triggerLegacyDistillationUpgrade !== 'function') return
    setUpgrading(true)
    try {
      await triggerLegacyDistillationUpgrade(materialId)
      await qc.invalidateQueries({ queryKey: ['material', 'distillation', materialId] })
      await qc.invalidateQueries({ queryKey: ['distillation'] })
      toast.info(tr('已加入后台重蒸队列，手动修改的内容会自动保留'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('触发重蒸失败，请稍后重试')))
    } finally {
      setUpgrading(false)
    }
  }

  const countText =
    docRole === 'exam' || isSingleDoc
      ? `${pct}%`
      : book.total_chapters > 0
        ? `${book.distilled_chapters}/${book.total_chapters} ${tr('章')} · ${pct}%`
        : `${pct}%`

  const barTitle =
    docRole === 'exam'
      ? tr('试卷套路蒸馏进度')
      : isSingleDoc
        ? tr('整篇知识蒸馏进度')
        : tr('整本书知识蒸馏进度')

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
    !isActive && (book.status === 'completed' || overview?.document || overview?.book || overview?.exam),
  )

  return (
    <div className={s.bookCard} role="region" aria-label={barTitle}>
      <div className={s.headerRow}>
        <div className={s.titleGroup}>
          <StatusIcon status={book.status} size={15} />
          <span>{barTitle}</span>
          <span className={s.statusPill} data-tone={tone}>
            {statusBadgeText(book.status)}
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
              ) : book.status === 'failed' || book.status === 'cancelled' || book.status === 'disabled' ? (
                <RotateCw size={12} strokeWidth={1.6} aria-hidden />
              ) : (
                <Play size={11} strokeWidth={1.7} aria-hidden />
              )}
              <span>
                {book.status === 'failed'
                  ? tr('重试蒸馏')
                  : book.status === 'cancelled' || book.status === 'disabled'
                    ? tr('重新蒸馏')
                    : book.status === 'skipped_low_value'
                      ? tr('仍要蒸馏')
                      : book.distilled_chapters > 0
                        ? tr('补全其余章节')
                        : isSingleDoc
                          ? tr('开始整篇蒸馏')
                          : tr('开始全书蒸馏')}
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
            disabled={upgrading}
            onClick={() => void handleUpgradeMaterial()}
          >
            {upgrading ? (
              <Loader2 size={11} strokeWidth={1.7} className={s.spin} aria-hidden />
            ) : (
              <RotateCw size={11} strokeWidth={1.7} aria-hidden />
            )}
            <span>{upgrading ? tr('重蒸排队中…') : tr('升级此资料')}</span>
          </button>
        </div>
      )}

      {drawerOpen && hasSkeleton && (
        <SkeletonPreviewDrawer
          book={overview?.book}
          doc={overview?.document}
          exam={overview?.exam}
        />
      )}
    </div>
  )
}

export function FolderDistillationBar({
  folderPath,
}: {
  folderPath: string
}) {
  const qc = useQueryClient()
  const query = useFolderDistillation(folderPath)
  const overview = query.data
  const [triggering, setTriggering] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [drawerOpen, setDrawerOpen] = useState(false)

  if (!overview || overview.progress.total_materials === 0) return null

  const prog = overview.progress
  const tone = statusTone(prog.status)
  const isActive = prog.is_active
  const pct = Math.max(0, Math.min(100, Math.round(prog.percent)))
  const hasSkeleton = Boolean(overview.folder)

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
        <SkeletonPreviewDrawer book={overview.folder as unknown as Record<string, unknown>} />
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
      ? `${tr('本章')}：${chapter.label}｜${tr('全书')}：${book.distilled_chapters}/${book.total_chapters} ${tr('章')}（${book.percent}%）`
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
              {tr('整本书进度')}：{book.distilled_chapters}/{book.total_chapters} {tr('章')}（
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
