import { useState } from 'react'
import { BookOpenCheck, FolderInput, ListChecks, Trash2, X } from 'lucide-react'
import { Button, Confirm, Dialog, GlassCapsule, Tooltip, toast } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import { startBatchLearningPipeline, type BatchLearningResult } from '../../services/learningApi'
import { PlanProposalSheet } from '../learning/PlanProposalSheet'
import s from './materials.module.css'

interface Props {
  selectedIds: number[]
  visibleIds: number[]
  onToggleMode: () => void
  onSelectVisible: () => void
  onClear: () => void
  onRequestMove: () => void
  onBatchDelete: (ids: number[]) => Promise<void>
}

/** Bulk material tools: move to folder, delete, and draft study-plan analysis. */
export function MaterialBulkTools({
  selectedIds,
  visibleIds,
  onToggleMode,
  onSelectVisible,
  onClear,
  onRequestMove,
  onBatchDelete,
}: Props) {
  const [processing, setProcessing] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [results, setResults] = useState<BatchLearningResult[] | null>(null)
  const [proposalId, setProposalId] = useState<number | null>(null)

  const analyze = async () => {
    if (!selectedIds.length || processing) return
    if (selectedIds.length > 20) {
      toast.warning('单次批量分析最多支持 20 份资料，请缩减勾选数量后再分析')
      return
    }
    setProcessing(true)
    try {
      const response = await startBatchLearningPipeline(selectedIds)
      setResults(response.results)
      toast.success('批量分析完成', { description: '请逐份检查学习方案，确认后才会创建学习任务。' })
    } catch (error) {
      toast.error(getApiErrorMessage(error, '批量分析失败'))
    } finally {
      setProcessing(false)
    }
  }

  const runBatchDelete = async () => {
    if (!selectedIds.length || processing) return
    setProcessing(true)
    try {
      await onBatchDelete(selectedIds)
      setConfirmDelete(false)
    } finally {
      setProcessing(false)
    }
  }

  return (
    <>
      <div className={s.bulkDockWrap}>
        <GlassCapsule className={s.bulkDock} role="region" aria-label="批量操作">
          <span
            className={s.bulkDockCount}
            title={`已选 ${selectedIds.length} 份`}
            aria-label={`已选 ${selectedIds.length} 份`}
          >
            <ListChecks size={13} aria-hidden />
            <span>{selectedIds.length}</span>
          </span>

          {visibleIds.length > 0 && (
            <Tooltip label={`全选当前列表 (${visibleIds.length})`}>
              <Button
                size="sm"
                variant="ghost"
                className={s.bulkDockTextBtn}
                data-capsule-item=""
                aria-label={`全选当前列表 (${visibleIds.length})`}
                onClick={onSelectVisible}
              >
                <span aria-hidden>全选</span>
                <span className="mx-visually-hidden">{`全选当前列表 (${visibleIds.length})`}</span>
              </Button>
            </Tooltip>
          )}

          {selectedIds.length > 0 && (
            <Button
              size="sm"
              variant="ghost"
              className={s.bulkDockTextBtn}
              data-capsule-item=""
              onClick={onClear}
            >
              清空
            </Button>
          )}

          <span className={s.bulkDockDivider} aria-hidden />

          <Tooltip label="移动到文件夹">
            <button
              type="button"
              className={s.bulkDockIconBtn}
              data-capsule-item=""
              aria-label="移动到文件夹"
              disabled={!selectedIds.length || processing}
              onClick={onRequestMove}
            >
              <FolderInput size={14} aria-hidden />
              <span className="mx-visually-hidden">移动到文件夹</span>
            </button>
          </Tooltip>

          <Button
            size="sm"
            variant="primary"
            className={s.bulkDockAnalyze}
            icon={<BookOpenCheck />}
            disabled={!selectedIds.length || processing}
            loading={processing}
            onClick={() => void analyze()}
          >
            {processing ? '处理中…' : '批量分析'}
          </Button>

          <Tooltip label="批量删除">
            <button
              type="button"
              className={s.bulkDockIconBtn}
              data-tone="danger"
              data-capsule-item=""
              aria-label="批量删除"
              disabled={!selectedIds.length || processing}
              onClick={() => setConfirmDelete(true)}
            >
              <Trash2 size={14} aria-hidden />
              <span className="mx-visually-hidden">批量删除</span>
            </button>
          </Tooltip>

          <Tooltip label="退出多选">
            <button
              type="button"
              className={s.bulkDockIconBtn}
              data-capsule-item=""
              aria-label="退出多选"
              onClick={onToggleMode}
            >
              <X size={14} aria-hidden />
              <span className="mx-visually-hidden">退出多选</span>
            </button>
          </Tooltip>
        </GlassCapsule>
      </div>

      <Confirm
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        tone="danger"
        title={`删除选中的 ${selectedIds.length} 份资料？`}
        description="删除后将同步清理对应的检索索引和章节，无法恢复。你的笔记、学习目标和任务都会保留。"
        confirmLabel="确认删除"
        onConfirm={runBatchDelete}
      />

      <Dialog
        open={results !== null}
        onOpenChange={v => !v && setResults(null)}
        title="批量分析结果"
        description="下方是草案，不是已创建的学习任务。点击查看并确认，才能生成正式任务。"
        width={38}
        footer={
          <Button variant="secondary" onClick={() => setResults(null)}>
            完成
          </Button>
        }
      >
        <ul className={s.bulkResults}>
          {results?.map((result, i) => (
            <li key={String(result.material_id) + '-' + i}>
              <span className={s.bulkResultName}>{result.material_title || '资料 #' + result.material_id}</span>
              {result.error ? (
                <small role="alert">{result.error}</small>
              ) : result.proposal?.id ? (
                <Button size="sm" variant="secondary" onClick={() => setProposalId(result.proposal!.id)}>
                  查看并确认方案
                </Button>
              ) : (
                <small>
                  {result.status === 'already_planned'
                    ? '已安排学习计划'
                    : result.status === 'no_text'
                      ? '缺少可读取的文字'
                      : result.status === 'no_chapters'
                        ? '暂未识别到章节'
                        : result.status === 'partial'
                          ? '分析部分完成，尚无可确认的草案'
                          : '无可确认的草案'}
                </small>
              )}
            </li>
          ))}
        </ul>
      </Dialog>

      <PlanProposalSheet
        proposalId={proposalId}
        onClose={() => setProposalId(null)}
        onConfirmed={() => {
          setProposalId(null)
          toast.success('学习方案已确认并创建')
        }}
      />
    </>
  )
}
