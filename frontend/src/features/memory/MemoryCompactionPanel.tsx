import { useState } from 'react'
import { ArrowRight, CheckCheck, ChevronDown, ChevronRight, Layers, Lock, Minimize2, Sparkles, Undo2 } from 'lucide-react'
import { Badge, Button, toast } from '../../ui'
import { tr, trf } from '../../i18n'
import { formatStamp } from '../../lib/dates'
import {
  applyMemoryCompaction,
  dismissMemoryCompaction,
  narrowMemoryCompaction,
  undoMemoryCompaction,
  type MemoryCompactionHistoryItem,
  type MemoryCompactionOverview,
  type MemoryCompactionProposal,
  type MemoryCompactionScanResponse,
} from '../../services/memoryApi'
import {
  categoryLabel,
  confidenceLabel,
  isUserFacingCompactionProposal,
  readableCompactionValue,
} from './memoryModel'
import s from './memory.module.css'

const TYPE_META: Record<string, { label: string; tone: 'ink' | 'evidence' | 'warning' | 'neutral' }> = {
  dedupe: { label: '同类压缩', tone: 'ink' },
  enrich: { label: '细节补充', tone: 'evidence' },
  abstract: { label: '规律提炼', tone: 'evidence' },
  evolve: { label: '状态演进', tone: 'warning' },
}

const SCOPE_LABELS: Record<string, string> = {
  global: '适用全部章节',
  material: '适用当前资料各章',
  chapter: '仅限原章节范围',
}

function compactionTypeMeta(type: string) {
  return TYPE_META[type] ?? { label: '精简合并', tone: 'neutral' as const }
}

function scopeLabel(scope: string | null | undefined): string | null {
  if (!scope) return null
  return SCOPE_LABELS[scope] ?? null
}

export interface MemoryCompactionPanelProps {
  overview: MemoryCompactionOverview | null | undefined
  scanning: boolean
  scanSummary: MemoryCompactionScanResponse | null
  expanded: boolean
  onExpandedChange: (next: boolean) => void
  onScan: () => void | Promise<void>
  onMutated: () => void
}

export function MemoryCompactionPanel({
  overview,
  scanning,
  scanSummary,
  expanded,
  onExpandedChange,
  onScan,
  onMutated,
}: MemoryCompactionPanelProps) {
  const [busyId, setBusyId] = useState<string | null>(null)
  const [batchBusy, setBatchBusy] = useState(false)
  const [undoBusyId, setUndoBusyId] = useState<string | null>(null)
  const [narrowBusyId, setNarrowBusyId] = useState<string | null>(null)
  const [historyToggled, setHistoryToggled] = useState<boolean | null>(null)

  const proposals: MemoryCompactionProposal[] = (overview?.proposals ?? []).filter(
    p => p.status === 'pending' && isUserFacingCompactionProposal(p),
  )
  const activeHistory: MemoryCompactionHistoryItem[] = (overview?.history ?? []).filter(
    h => !h.reverted,
  )
  const autoAppliedHistoryCount = activeHistory.filter(h => h.auto_applied).length
  const hasDetails = proposals.length > 0 || activeHistory.length > 0 || Boolean(scanSummary)
  const showBody = expanded && hasDetails
  const historyOpen = historyToggled ?? (proposals.length === 0 && Boolean(scanSummary?.auto_merged_groups))

  const applyOne = async (proposal: MemoryCompactionProposal) => {
    setBusyId(proposal.id)
    try {
      const res = await applyMemoryCompaction([proposal.id])
      if (!res?.ok) {
        toast.error(tr('合并未能完成，请稍后重试'))
        return
      }
      toast.success(tr('已确认合并，可随时在合并记录中一键还原'))
      onMutated()
    } finally {
      setBusyId(null)
    }
  }

  const applyAll = async () => {
    if (proposals.length === 0) return
    setBatchBusy(true)
    try {
      const res = await applyMemoryCompaction(proposals.map(p => p.id))
      if (!res?.ok) {
        toast.error(tr('批量合并失败，请稍后重试'))
        return
      }
      toast.success(trf('已确认合并 {0} 组记忆，均可随时撤销', [res.applied_count]))
      onMutated()
    } finally {
      setBatchBusy(false)
    }
  }

  const dismissOne = async (proposal: MemoryCompactionProposal) => {
    setBusyId(proposal.id)
    try {
      const ok = await dismissMemoryCompaction(proposal.id)
      if (!ok) {
        toast.error(tr('操作失败，请稍后重试'))
        return
      }
      toast.success(tr('已保留原条目，暂不合并'))
      onMutated()
    } finally {
      setBusyId(null)
    }
  }

  const undoOne = async (item: MemoryCompactionHistoryItem) => {
    setUndoBusyId(item.merge_group_id)
    try {
      const res = await undoMemoryCompaction(item.merge_group_id)
      if (!res?.ok) {
        toast.error(tr('还原失败，请稍后重试'))
        return
      }
      toast.success(trf('已还原 {0} 条原记忆', [res.restored_ids.length]))
      onMutated()
    } finally {
      setUndoBusyId(null)
    }
  }

  const narrowOne = async (item: MemoryCompactionHistoryItem) => {
    setNarrowBusyId(item.merge_group_id)
    try {
      const res = await narrowMemoryCompaction(item.merge_group_id)
      if (!res?.ok) {
        toast.error(tr('收窄范围失败，请稍后重试'))
        return
      }
      toast.success(tr('已收窄为原章节范围，后续不再自动泛化'))
      onMutated()
    } finally {
      setNarrowBusyId(null)
    }
  }

  // Graceful degradation: when the compaction endpoint returns null (e.g. 404 before backend rollout)
  // and no scan summary exists, hide passively without noise.
  if (overview === null && !scanSummary) return null

  return (
    <section className={s.compactionPanel} aria-label={tr('记忆精简与可逆合并')}>
      <div className={s.compactionBar}>
        <div className={s.compactionBarMain}>
          <div className={s.compactionHeading}>
            <Layers aria-hidden />
            <span>记忆精简与可逆合并</span>
            {proposals.length > 0 && (
              <Badge tone="evidence">{trf('{0} 条待确认', [proposals.length])}</Badge>
            )}
            {proposals.length === 0 && autoAppliedHistoryCount > 0 && (
              <Badge tone="neutral">{trf('已自动整理 {0} 组 · 可撤销', [autoAppliedHistoryCount])}</Badge>
            )}
            {proposals.length === 0 && autoAppliedHistoryCount === 0 && activeHistory.length > 0 && (
              <Badge tone="neutral">{trf('{0} 条可撤销记录', [activeHistory.length])}</Badge>
            )}
          </div>
          <div className={s.compactionSub}>
            <span>相似或互补记忆由教练自动合并 · 仅明显矛盾或拿不准时请你拍板 · 手动锁定的记忆会自动跳过</span>
            {overview?.last_scanned_at && (
              <span>· {trf('上次扫描 {0}', [formatStamp(overview.last_scanned_at)])}</span>
            )}
          </div>
        </div>
        <div className={s.compactionBarActions}>
          {showBody && proposals.length >= 2 && (
            <Button
              size="sm"
              variant="primary"
              icon={<CheckCheck />}
              loading={batchBusy}
              disabled={busyId !== null}
              onClick={() => void applyAll()}
            >
              全部确认合并
            </Button>
          )}
          <Button
            size="sm"
            variant="secondary"
            icon={<Sparkles />}
            loading={scanning}
            onClick={() => void onScan()}
          >
            扫描合并重复记忆
          </Button>
          {hasDetails && (
            <Button
              size="sm"
              variant="ghost"
              aria-expanded={showBody}
              onClick={() => onExpandedChange(!expanded)}
            >
              {showBody ? tr('收起') : tr('查看详情')}
            </Button>
          )}
        </div>
      </div>

      {showBody && (
        <div className={s.compactionBody}>
          {scanSummary && (
            <div className={s.scanBanner} role="status">
              {scanSummary.auto_merged_groups > 0 || scanSummary.pending_proposals > 0
                ? (scanSummary.auto_abstracted_groups ?? 0) > 0
                  ? trf('已扫描 {0} 条记忆：后台自动整理 {1} 组（含 {2} 条规律提炼），生成 {3} 条待确认提案，共减少 {4} 条冗余。', [
                    scanSummary.scanned_memories,
                    scanSummary.auto_merged_groups,
                    scanSummary.auto_abstracted_groups ?? 0,
                    scanSummary.pending_proposals,
                    scanSummary.reduced_entries,
                  ])
                  : trf('已扫描 {0} 条记忆：后台自动精简 {1} 组，生成 {2} 条待确认提案，共减少 {3} 条冗余。', [
                    scanSummary.scanned_memories,
                    scanSummary.auto_merged_groups,
                    scanSummary.pending_proposals,
                    scanSummary.reduced_entries,
                  ])
                : trf('已扫描 {0} 条记忆，当前内容已足够精简，暂未发现重复或需合并项。', [
                  scanSummary.scanned_memories,
                ])}
            </div>
          )}

          {proposals.length > 0 && (
            <div className={s.compactionList}>
              {proposals.map(proposal => {
                const typeMeta = compactionTypeMeta(proposal.compaction_type)
                const isBusy = batchBusy || busyId === proposal.id
                const pScope = proposal.compaction_type === 'abstract' ? scopeLabel(proposal.generalized_scope) : null
                return (
                  <article key={proposal.id} className={s.proposalCard} aria-label={proposal.title}>
                    <div className={s.proposalHead}>
                      <Badge tone={typeMeta.tone}>{tr(typeMeta.label)}</Badge>
                      <h3 className={s.proposalTitle}>{proposal.title}</h3>
                      {pScope && <Badge tone="neutral">{tr(pScope)}</Badge>}
                      {typeof proposal.merged_evidence_count === 'number' && proposal.merged_evidence_count > 0 && (
                        <span className={s.proposalMeta}>
                          {trf('整合 {0} 条线索', [proposal.merged_evidence_count])}
                        </span>
                      )}
                    </div>

                    <div className={s.compactionDiff}>
                      <div className={s.diffPane} data-side="source">
                        <span className={s.diffLabel}>
                          {trf('原条目（{0} 条）', [proposal.source_memories.length || proposal.source_memory_ids.length])}
                        </span>
                        <ul className={s.sourceList}>
                          {proposal.source_memories.map(src => (
                            <li key={src.id} className={s.sourceItem}>
                              {src.is_locked ? <Lock size={12} aria-hidden style={{ marginRight: 4, verticalAlign: '-1px' }} /> : null}
                              {readableCompactionValue(src.memory_value, src)}
                              <span className={s.sourceItemMeta}>
                                {categoryLabel(src.category)}
                                {typeof src.confidence === 'number' ? ` · ${tr(confidenceLabel(src.confidence))}` : ''}
                              </span>
                            </li>
                          ))}
                        </ul>
                      </div>

                      <span className={s.arrow} aria-hidden>
                        <ArrowRight />
                      </span>

                      <div className={s.diffPane} data-side="merged">
                        <span className={s.diffLabel}>
                          {proposal.compaction_type === 'abstract' ? tr('提炼后通用偏好') : tr('合并后核心表述')}
                        </span>
                        <p className={s.proposedValue}>
                          {readableCompactionValue(proposal.proposed_value, {
                            category: proposal.proposed_category,
                            memory_key: proposal.proposed_key,
                          })}
                        </p>
                        <span className={s.sideMeta}>
                          {categoryLabel(proposal.proposed_category)}
                          {typeof proposal.proposed_confidence === 'number'
                            ? ` · ${tr(confidenceLabel(proposal.proposed_confidence))}`
                            : ''}
                        </span>
                      </div>
                    </div>

                    {proposal.reason && (
                      <p className={s.proposalReason}>{proposal.reason}</p>
                    )}

                    <div className={s.proposalActions}>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={isBusy}
                        onClick={() => void dismissOne(proposal)}
                      >
                        暂不合并
                      </Button>
                      <Button
                        size="sm"
                        variant="primary"
                        loading={busyId === proposal.id}
                        disabled={isBusy}
                        onClick={() => void applyOne(proposal)}
                      >
                        确认合并
                      </Button>
                    </div>
                  </article>
                )
              })}
            </div>
          )}

          {activeHistory.length > 0 && (
            <div className={s.historySection}>
              <button
                type="button"
                className={s.historyToggle}
                aria-expanded={historyOpen}
                onClick={() => setHistoryToggled(!historyOpen)}
              >
                {historyOpen ? <ChevronDown size={15} aria-hidden /> : <ChevronRight size={15} aria-hidden />}
                <span>最近合并记录（可一键撤销）</span>
                <Badge tone="neutral">{activeHistory.length}</Badge>
              </button>

              {historyOpen && (
                <div className={s.historyList}>
                  {activeHistory.map(item => {
                    const typeMeta = compactionTypeMeta(item.compaction_type)
                    const hScope = item.compaction_type === 'abstract' ? scopeLabel(item.generalized_scope) : null
                    const sourceRows = (item.original_memories && item.original_memories.length > 0)
                      ? item.original_memories
                      : item.merged_memories
                    const anyRowBusy = (undoBusyId !== null && undoBusyId !== item.merge_group_id)
                      || (narrowBusyId !== null && narrowBusyId !== item.merge_group_id)
                    return (
                      <article key={item.merge_group_id} className={s.historyCard}>
                        <div className={s.historyContent}>
                          <div className={s.historyMeta}>
                            <Badge tone={item.auto_applied ? 'neutral' : 'success'}>
                              {item.auto_applied ? tr('后台自动合并') : tr('手动确认')}
                            </Badge>
                            <Badge tone={typeMeta.tone}>{tr(typeMeta.label)}</Badge>
                            {hScope && <Badge tone="neutral">{tr(hScope)}</Badge>}
                            <span>{formatStamp(item.applied_at)}</span>
                          </div>
                          <p className={s.historyValue}>
                            {readableCompactionValue(item.resulting_value)}
                          </p>
                          {item.reason && (
                            <p className={s.historyReason}>{item.reason}</p>
                          )}
                          {sourceRows.length > 0 && (
                            <ul className={s.historySources}>
                              {sourceRows.map(src => (
                                <li key={src.id}>{readableCompactionValue(src.memory_value, src)}</li>
                              ))}
                            </ul>
                          )}
                        </div>
                        <div className={s.historyActions}>
                          {item.can_narrow && (
                            <Button
                              size="sm"
                              variant="ghost"
                              icon={<Minimize2 />}
                              loading={narrowBusyId === item.merge_group_id}
                              disabled={anyRowBusy || undoBusyId === item.merge_group_id}
                              onClick={() => void narrowOne(item)}
                            >
                              仅限原范围
                            </Button>
                          )}
                          <Button
                            size="sm"
                            variant="secondary"
                            icon={<Undo2 />}
                            loading={undoBusyId === item.merge_group_id}
                            disabled={anyRowBusy || narrowBusyId === item.merge_group_id}
                            onClick={() => void undoOne(item)}
                          >
                            一键还原
                          </Button>
                        </div>
                      </article>
                    )
                  })}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  )
}
