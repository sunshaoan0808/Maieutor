import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  batch: vi.fn(),
  archive: vi.fn(),
}))
vi.mock('../../services/learningApi', async (original) => ({
  ...await original<object>(),
  startBatchLearningPipeline: api.batch,
}))
vi.mock('../../services/conversationApi', async (original) => ({
  ...await original<object>(),
  archiveUnassignedMaterials: api.archive,
}))
vi.mock('../learning/PlanProposalSheet', () => ({
  PlanProposalSheet: ({ proposalId }: { proposalId: number | null }) =>
    proposalId ? <div data-testid="proposal-open">{proposalId}</div> : null,
}))
import { MaterialBulkTools } from './MaterialBulkTools'

let host: HTMLDivElement
let root: Root
const onArchived = vi.fn()
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  api.batch.mockReset().mockResolvedValue({ results: [
    { material_id: 1, material_title: 'Agent 基础', proposal: { id: 53, status: 'draft' }, status: 'ok' },
    { material_id: 2, material_title: '扫描资料', status: 'no_text', proposal: null },
  ], total_tasks: 0 })
  api.archive.mockReset().mockResolvedValue({
    added_count: 3, project_name: '未分类', project_id: 2, total_unassigned: 3,
  })
  onArchived.mockReset().mockResolvedValue(undefined)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => { await act(async () => root.unmount()); host.remove() })

function clickButton(text: string) {
  const el = [...document.querySelectorAll('button')].find(b => b.textContent?.includes(text))
  expect(el).toBeTruthy()
  el!.click()
}

it('bulk analysis creates reviewable proposals only, not tasks', async () => {
  await act(async () => root.render(<TooltipProvider><MaterialBulkTools
    selectedIds={[1, 2]} visibleIds={[1, 2]} onToggleMode={vi.fn()}
    onSelectVisible={vi.fn()} onClear={vi.fn()} onArchived={onArchived}
  /></TooltipProvider>))
  await act(async () => { clickButton('批量分析学习方案'); await new Promise(resolve => setTimeout(resolve, 30)) })
  expect(api.batch).toHaveBeenCalledWith([1, 2])
  expect(document.body.textContent).toContain('扫描资料')
  expect(document.body.textContent).toContain('查看并确认方案')
  await act(async () => clickButton('查看并确认方案'))
  expect(document.querySelector('[data-testid="proposal-open"]')?.textContent).toBe('53')
})

it('requires explicit confirmation before archiving unassigned materials', async () => {
  await act(async () => root.render(<TooltipProvider><MaterialBulkTools
    selectedIds={[]} visibleIds={[1]} onToggleMode={vi.fn()}
    onSelectVisible={vi.fn()} onClear={vi.fn()} onArchived={onArchived}
  /></TooltipProvider>))
  expect(api.archive).not.toHaveBeenCalled()
  await act(async () => clickButton('归档未分类资料'))
  expect(document.body.textContent).toContain('归档所有未分类资料')
  expect(api.archive).not.toHaveBeenCalled()
  await act(async () => { clickButton('确认归档'); await new Promise(resolve => setTimeout(resolve, 30)) })
  expect(api.archive).toHaveBeenCalledOnce()
  expect(onArchived).toHaveBeenCalledOnce()
})
