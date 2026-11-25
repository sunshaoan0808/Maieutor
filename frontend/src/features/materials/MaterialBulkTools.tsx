import { useState } from 'react'
import { BookOpenCheck, FolderInput, ListChecks } from 'lucide-react'
import { Button, Confirm, Dialog, toast } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import { archiveUnassignedMaterials } from '../../services/conversationApi'
import { startBatchLearningPipeline, type BatchLearningResult } from '../../services/learningApi'
import { PlanProposalSheet } from '../learning/PlanProposalSheet'
import s from './materials.module.css'

interface Props {
  selectedIds: number[]
  visibleIds: number[]
  onToggleMode: () => void
  onSelectVisible: () => void
  onClear: () => void
  onArchived: () => Promise<void>
}

/** Bulk analysis creates drafts only: confirming each study plan is a separate action. */
export function MaterialBulkTools({
  selectedIds, visibleIds, onToggleMode, onSelectVisible, onClear, onArchived,
}: Props) {
  const [processing, setProcessing] = useState(false)
  const [confirmArchive, setConfirmArchive] = useState(false)
  const [results, setResults] = useState<BatchLearningResult[] | null>(null)
  const [proposalId, setProposalId] = useState<number | null>(null)

  const analyze = async () => {
    if (!selectedIds.length || processing) return
    if (selectedIds.length > 20) { toast.warning('单次最多分析 20 份资料'); return }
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
  const archive = async () => {
    if (processing) return
    setProcessing(true)
    try {
      const response = await archiveUnassignedMaterials()
      await onArchived()
      setConfirmArchive(false)
      toast.success(response.added_count
        ? '已把 ' + response.added_count + ' 份未分类资料归入「' + response.project_name + '」'
        : '没有需要归档的未分类资料')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '归档未分类资料失败'))
      throw error
    } finally {
      setProcessing(false)
    }
  }

  return <>
    <div className={s.bulkBar} aria-label="资料批量操作">
      <span className={s.bulkCount}><ListChecks size={15} /> 已选 {selectedIds.length} 份</span>
      <button type="button" disabled={!visibleIds.length} onClick={onSelectVisible}>选中当前列表（最多20份）</button>
      <button type="button" disabled={!selectedIds.length} onClick={onClear}>清空</button>
      <Button size="sm" variant="secondary" disabled={processing || selectedIds.length === 0}
        loading={processing} onClick={() => void analyze()} icon={<BookOpenCheck size={15} />}>批量分析学习方案</Button>
      <Button size="sm" variant="ghost" onClick={() => setConfirmArchive(true)} disabled={processing}
        icon={<FolderInput size={15} />}>归档未分类资料</Button>
      <button type="button" onClick={onToggleMode}>退出多选</button>
    </div>
    <Confirm open={confirmArchive} onOpenChange={setConfirmArchive} title="归档所有未分类资料？"
      description="将没有归属项目的资料关联到「未分类」项目，不会删除原文件或自动生成学习任务。"
      confirmLabel="确认归档" onConfirm={archive} />
    <Dialog open={results !== null && proposalId === null} onOpenChange={v => !v && setResults(null)}
      title="批量分析结果" description="下方是草案，不是已创建的学习任务。点击查看并确认，才能生成正式任务。" width={38}
      footer={<Button variant="secondary" onClick={() => setResults(null)}>完成</Button>}>
      <ul className={s.bulkResults}>
        {results?.map((result, i) => <li key={String(result.material_id) + '-' + i}>
          <span className={s.bulkResultName}>{result.material_title || '资料 #' + result.material_id}</span>
          {result.error ? <small role="alert">{result.error}</small> :
            result.proposal?.id ? <Button size="sm" variant="secondary"
              onClick={() => setProposalId(result.proposal!.id)}>查看并确认方案</Button> :
              <small>{result.status === 'already_planned' ? '已安排学习计划' :
                result.status === 'no_text' ? '缺少可读取的文字' :
                result.status === 'no_chapters' ? '暂未识别到章节' :
                result.status === 'partial' ? '分析部分完成，尚无可确认的草案' : '无可确认的草案'}</small>}
        </li>)}
      </ul>
    </Dialog>
    <PlanProposalSheet proposalId={proposalId}
      onClose={() => setProposalId(null)}
      onConfirmed={() => {
        setProposalId(null)
        toast.success('学习方案已确认并创建')
      }} />
  </>
}
