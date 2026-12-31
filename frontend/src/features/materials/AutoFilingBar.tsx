import { useEffect, useState } from 'react'
import {
  ArrowRight,
  ChevronDown,
  ChevronUp,
  Folder,
  FolderInput,
  Loader2,
  Sparkles,
  Undo2,
  X,
} from 'lucide-react'
import { tr, trf } from '../../i18n'
import type { AutoFileBatchResponse, AutoFileMovedItem } from '../../services/materialApi'
import s from './autoFilingBar.module.css'

const ROLE_LABELS: Record<string, string> = {
  exam: '试卷',
  notes: '笔记',
  reference: '参考',
}

export interface AutoFilingBarProps {
  filingCount: number
  batch: AutoFileBatchResponse | null
  undoingKey: string | null
  onLocate: (item: AutoFileMovedItem) => void
  onReassign: (item: AutoFileMovedItem) => void
  onUndoAll: () => void | Promise<void>
  onUndoItem: (item: AutoFileMovedItem) => void | Promise<void>
  onDismiss: () => void
}

/**
 * Minimalist Liquid Glass floating notification bar for automatic material filing.
 * Zero permanent toolbar buttons: surfaces quietly only when newly dropped root
 * materials are being filed or were just organized, with 1-click locate, reassign,
 * and atomic undo.
 */
export function AutoFilingBar({
  filingCount,
  batch,
  undoingKey,
  onLocate,
  onReassign,
  onUndoAll,
  onUndoItem,
  onDismiss,
}: AutoFilingBarProps) {
  const [expanded, setExpanded] = useState(false)
  const [collapsed, setCollapsed] = useState(false)
  const [hovered, setHovered] = useState(false)

  const activeItems = (batch?.moved ?? []).filter(item => !item.reverted)
  const batchId = batch?.batch_id ?? null

  // Reset UI expansion state whenever a fresh batch arrives.
  useEffect(() => {
    setExpanded(false)
    setCollapsed(false)
  }, [batchId])

  // Auto-tuck into a quiet compact pill after 12s unless expanded or hovered.
  useEffect(() => {
    if (!batchId || activeItems.length === 0 || expanded || collapsed || hovered) return
    const timer = window.setTimeout(() => setCollapsed(true), 12_000)
    return () => window.clearTimeout(timer)
  }, [batchId, activeItems.length, expanded, collapsed, hovered])

  if (filingCount <= 0 && (!batchId || activeItems.length === 0)) {
    return null
  }

  // Quiet in-flight status pill
  if (filingCount > 0 && (!batchId || activeItems.length === 0)) {
    return (
      <div className={s.host} role="status" aria-live="polite">
        <div className={s.bar} data-state="working">
          <span className={s.iconWrap} data-active="true" aria-hidden>
            <Loader2 size={13} strokeWidth={1.7} className={s.spin} />
          </span>
          <span className={s.message}>
            {filingCount === 1
              ? tr('正在自动识别并归入合适文件夹…')
              : trf('正在自动归类 {0} 份新资料…', [filingCount])}
          </span>
        </div>
      </div>
    )
  }

  // Quiet collapsed reminder pill so users never lose undo access
  if (collapsed) {
    return (
      <div className={s.host} role="status" aria-live="polite">
        <div className={s.miniPill}>
          <button
            type="button"
            className={s.miniTrigger}
            onClick={() => setCollapsed(false)}
          >
            <Sparkles size={12} strokeWidth={1.6} aria-hidden />
            <span>{trf('刚刚自动归类了 {0} 份资料 · 查看或撤回', [activeItems.length])}</span>
          </button>
          <button
            type="button"
            className={s.closeBtn}
            aria-label={tr('关闭提示')}
            onClick={onDismiss}
          >
            <X size={12.5} strokeWidth={1.6} />
          </button>
        </div>
      </div>
    )
  }

  const folderCount = new Set(activeItems.map(item => item.target_folder)).size
  const singleItem = activeItems.length === 1 ? activeItems[0] : null
  const singleRole = singleItem ? ROLE_LABELS[singleItem.new_role] : undefined
  const allBusy = undoingKey === 'all'

  return (
    <div
      className={s.host}
      role="status"
      aria-live="polite"
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
    >
      {expanded && activeItems.length > 1 && (
        <div className={s.sheet} aria-label={tr('本次自动整理去向')}>
          <div className={s.sheetHead}>
            <span className={s.sheetTitle}>{tr('本次自动整理去向')}</span>
            <span className={s.sheetHint}>{tr('点击目录即可定位，随时可换位或撤回')}</span>
          </div>
          <ul className={s.sheetList}>
            {activeItems.map(item => {
              const roleLabel = ROLE_LABELS[item.new_role]
              const itemBusy = allBusy || undoingKey === String(item.material_id)
              return (
                <li key={item.material_id} className={s.sheetRow}>
                  <div className={s.sheetFile}>
                    <button
                      type="button"
                      className={s.fileNameBtn}
                      title={item.leaf_title}
                      onClick={() => onLocate(item)}
                    >
                      {item.leaf_title}
                    </button>
                    {roleLabel && (
                      <span className={s.roleBadge} data-role={item.new_role}>
                        {tr(roleLabel)}
                      </span>
                    )}
                  </div>

                  <div className={s.sheetDest}>
                    <ArrowRight size={11.5} strokeWidth={1.5} className={s.destArrow} aria-hidden />
                    <button
                      type="button"
                      className={s.folderChip}
                      onClick={() => onLocate(item)}
                      title={trf('定位到「{0}」', [item.target_folder])}
                    >
                      <Folder size={11.5} strokeWidth={1.5} aria-hidden />
                      <span>{item.target_folder}</span>
                    </button>
                  </div>

                  <div className={s.sheetRowActions}>
                    <button
                      type="button"
                      className={s.rowTextBtn}
                      disabled={itemBusy}
                      onClick={() => onReassign(item)}
                    >
                      {tr('换位置')}
                    </button>
                    <button
                      type="button"
                      className={s.rowTextBtn}
                      disabled={itemBusy}
                      onClick={() => void onUndoItem(item)}
                    >
                      {itemBusy ? tr('撤回中…') : tr('撤回')}
                    </button>
                  </div>
                </li>
              )
            })}
          </ul>
        </div>
      )}

      <div className={s.bar}>
        <span className={s.iconWrap} aria-hidden>
          <Sparkles size={13} strokeWidth={1.6} />
        </span>

        {singleItem ? (
          <div className={s.singleSummary}>
            <span className={s.message}>{tr('已自动归入')}</span>
            <button
              type="button"
              className={s.folderLink}
              onClick={() => onLocate(singleItem)}
              title={trf('定位到「{0}」', [singleItem.target_folder])}
            >
              <Folder size={12} strokeWidth={1.6} aria-hidden />
              <span>{singleItem.target_folder}</span>
            </button>
            {singleRole && (
              <span className={s.roleBadge} data-role={singleItem.new_role}>
                {tr(singleRole)}
              </span>
            )}
          </div>
        ) : (
          <span className={s.message}>
            {trf('已自动整理 {0} 份资料到 {1} 个文件夹', [activeItems.length, folderCount])}
          </span>
        )}

        <div className={s.actions}>
          {singleItem ? (
            <button
              type="button"
              className={s.actionBtn}
              disabled={allBusy}
              onClick={() => onReassign(singleItem)}
            >
              <FolderInput size={12.5} strokeWidth={1.5} aria-hidden />
              <span>{tr('换位置')}</span>
            </button>
          ) : (
            <button
              type="button"
              className={s.actionBtn}
              aria-expanded={expanded}
              onClick={() => setExpanded(v => !v)}
            >
              <span>{expanded ? tr('收起去向') : tr('查看去向')}</span>
              {expanded ? (
                <ChevronDown size={13} strokeWidth={1.6} aria-hidden />
              ) : (
                <ChevronUp size={13} strokeWidth={1.6} aria-hidden />
              )}
            </button>
          )}

          <button
            type="button"
            className={s.actionBtn}
            data-tone="undo"
            disabled={allBusy}
            onClick={() => void onUndoAll()}
          >
            <Undo2 size={12.5} strokeWidth={1.5} aria-hidden />
            <span>
              {allBusy
                ? tr('撤回中…')
                : singleItem
                  ? tr('撤回')
                  : tr('全部撤回')}
            </span>
          </button>

          <button
            type="button"
            className={s.closeBtn}
            aria-label={tr('关闭提示')}
            onClick={onDismiss}
          >
            <X size={13} strokeWidth={1.6} />
          </button>
        </div>
      </div>
    </div>
  )
}
