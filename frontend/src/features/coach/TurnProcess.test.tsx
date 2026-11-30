import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { TurnProcess } from './TurnProcess'
import { continueExecutionFromCheckpoint, getExecutionEventJournal, getExecutionSnapshot } from '../../services/chatApi'

vi.mock('../../services/chatApi', () => ({
  getExecutionSnapshot: vi.fn(), getExecutionEventJournal: vi.fn(),
  continueExecutionFromCheckpoint: vi.fn(),
}))

let root: Root
let host: HTMLDivElement
beforeEach(() => {
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  vi.mocked(getExecutionEventJournal).mockResolvedValue({
    run_id: '11111111-1111-4111-8111-111111111111',
    events: [{ run_id: '11111111-1111-4111-8111-111111111111',
      type: 'tool_call_finished', seq: 7, event_id: '11111111-1111-4111-8111-111111111111:7',
      tool: 'search_notes', status: 'ok', duration_ms: 12 }],
    next_after_seq: 7, has_more: false, replay_mode: 'durable_metadata_only',
    can_replay_model_tokens: false, can_auto_reexecute_tools: false,
  })
  vi.mocked(getExecutionSnapshot).mockResolvedValue({
    run_id: '11111111-1111-4111-8111-111111111111',
    status: 'interrupted', stop_reason: null,
    updated_at: '2026-11-17T00:00:00Z',
    recovered_from: 'durable_receipts',
    can_auto_reexecute_tools: false,
    can_resume_model: false,
    steps: [{ call_id: 'c1', tool: 'search_notes', status: 'ok', duration_ms: 12, summary: 'one result' }],
  })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.clearAllMocks()
})

it('shows real running/failed tool steps and accessible expansion control', async () => {
  await act(async () => root.render(<TurnProcess active steps={[
    { call_id: 'a', tool: 'search_notes', status: 'running' },
    { call_id: 'b', tool: 'fetch_url', status: 'error', summary: 'Timed out' },
  ]} execution={{ runId: 'r', lastSeq: 4, status: 'running', needsConfirmation: false, phase: 'tool_execution' }} />))
  expect(host.textContent).toContain('Agent 工具执行中')
  expect(host.textContent).toContain('失败')
  expect(host.querySelector('button[aria-expanded="true"]')).toBeTruthy()
  expect(host.textContent).toContain('Timed out')
})

it('recovers persisted step summaries only after explicit read-only action', async () => {
  await act(async () => root.render(<TurnProcess
    steps={[{ call_id: 'c1', tool: 'search_notes', status: 'interrupted' }]}
    status="interrupted"
    runId="11111111-1111-4111-8111-111111111111"
    conversationId={42} />))
  expect(getExecutionSnapshot).not.toHaveBeenCalled()
  expect(host.textContent).toContain('0/1 步完成')
  const recover = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('查看已保存步骤'))!
  expect(recover).toBeTruthy()
  await act(async () => recover.click())
  expect(getExecutionSnapshot).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 42)
  expect(host.textContent).toContain('one result')
  expect(host.textContent).toContain('非完整流式回放')
})

it('only starts a new read-only continuation after preview and explicit paid-call consent', async () => {
  vi.mocked(getExecutionSnapshot).mockResolvedValueOnce({
    run_id: '11111111-1111-4111-8111-111111111111',
    status: 'interrupted', stop_reason: null, updated_at: '2026-11-17T00:00:00Z',
    recovered_from: 'durable_receipts', can_resume_model: false,
    can_continue_from_checkpoint: true, continuation_requires_confirmation: true,
    resume_strategy: 'new_read_only_model_turn',
    can_auto_reexecute_tools: false, steps: [{ call_id: 'x', tool: 'search_notes', status: 'ok' }],
  })
  vi.mocked(continueExecutionFromCheckpoint).mockImplementation(async (_turn, _conv, onChunk, onDone) => {
    onChunk('根据已保存内容继续')
    onDone()
  })
  const onResumed = vi.fn()
  await act(async () => root.render(<TurnProcess
    steps={[{ call_id: 'x', tool: 'search_notes', status: 'interrupted' }]}
    status="interrupted" runId="11111111-1111-4111-8111-111111111111"
    conversationId={42} onResumed={onResumed} />))
  expect(continueExecutionFromCheckpoint).not.toHaveBeenCalled()
  const preview = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('查看已保存步骤'))!
  await act(async () => preview.click())
  const resume = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('从检查点继续执行'))!
  expect(resume.disabled).toBe(true)
  const consent = host.querySelector<HTMLInputElement>('input[type="checkbox"]')!
  await act(async () => consent.click())
  expect(resume.disabled).toBe(false)
  await act(async () => resume.click())
  expect(continueExecutionFromCheckpoint).toHaveBeenCalledTimes(1)
  expect(vi.mocked(continueExecutionFromCheckpoint).mock.calls[0][0]).toBe('11111111-1111-4111-8111-111111111111')
  expect(vi.mocked(continueExecutionFromCheckpoint).mock.calls[0][1]).toBe(42)
  expect(onResumed).toHaveBeenCalledOnce()
  expect(host.textContent).toContain('根据已保存内容继续')
})

it('loads persisted metadata only by deliberate read without triggering a new model call', async () => {
  await act(async () => root.render(<TurnProcess
    steps={[{ call_id: 'c1', tool: 'search_notes', status: 'interrupted' }]}
    status="interrupted"
    runId="11111111-1111-4111-8111-111111111111" conversationId={42} />))
  expect(getExecutionEventJournal).not.toHaveBeenCalled()
  const snapshot = Array.from(host.querySelectorAll('button')).find(
    b => b.textContent?.includes('查看已保存步骤'))!
  await act(async () => snapshot.click())
  const journalButton = Array.from(host.querySelectorAll('button')).find(
    b => b.textContent?.includes('查看持久化事件'))!
  expect(journalButton).toBeTruthy()
  await act(async () => journalButton.click())
  expect(getExecutionEventJournal).toHaveBeenCalledWith(
    '11111111-1111-4111-8111-111111111111', 42, 0)
  expect(host.textContent).toContain('#7')
  expect(host.textContent).toContain('tool call finished')
  expect(host.textContent).toContain('不恢复原模型输出')
  expect(continueExecutionFromCheckpoint).not.toHaveBeenCalled()
})

it('does not show tool progress or fabricate steps when no tools were actually used', async () => {
  await act(async () => root.render(<TurnProcess steps={[]} active execution={{
    runId: 'r', lastSeq: 1, status: 'running', needsConfirmation: false,
  }} />))
  expect(host.textContent).toBe('')
})

it('renders web_search sources with provider/domain metadata badge and snippet tooltip', async () => {
  await act(async () => root.render(
    <TurnProcess
      active
      steps={[
        {
          call_id: 'ws1',
          tool: 'web_search',
          label: '联网搜索',
          status: 'ok',
          sources: [
            {
              title: 'Python 3.13 Release Notes',
              url: 'https://docs.python.org/3.13/whatsnew/',
              snippet: 'Summary of new features in Python 3.13.',
              source_provider: 'exa',
              source_domain: 'docs.python.org',
            },
          ],
        },
      ]}
    />,
  ))

  const link = host.querySelector<HTMLAnchorElement>('a[href="https://docs.python.org/3.13/whatsnew/"]')
  expect(link).toBeTruthy()
  expect(link?.getAttribute('title')).toBe('Summary of new features in Python 3.13.')
  expect(link?.textContent).toContain('Python 3.13 Release Notes')
  expect(link?.textContent).toContain('docs.python.org · exa')
})
