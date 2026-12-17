import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { toast } from '../../ui'
import { SettlementPanel, useConversationSettlement } from './SessionSettlementBar'

const { settle, getSettlement } = vi.hoisted(() => ({ settle: vi.fn(), getSettlement: vi.fn() }))
const onDraftsCreated = vi.fn(async () => {})
vi.mock('../../services/conversationApi', () => ({
  getConversationSettlement: getSettlement,
  settleConversation: settle,
}))
vi.mock('../../sync/SyncEngine', () => ({ syncEngine: { syncAll: vi.fn() } }))

function CoachSettlement() {
  const props = { conversationId: 9, messageCount: 2, onDraftsCreated }
  const settlement = useConversationSettlement(props)
  return <>
    <button onClick={settlement.handleSettle}>手动小结</button>
    <SettlementPanel conversationId={9} chapterId={null} settlement={settlement} onClose={vi.fn()} onSource={vi.fn()} />
  </>
}

it('keeps an inconclusive or partial check actionable and reports explicit zero without claiming mastery', async () => {
  const globals = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  const previous = globals.IS_REACT_ACT_ENVIRONMENT
  globals.IS_REACT_ACT_ENVIRONMENT = true
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.createElement('div')
  const root = createRoot(host)
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  const retry = () => [...host.querySelectorAll('button')].find(button => button.textContent === '重新检查')!.click()
  const success = vi.spyOn(toast, 'success').mockReturnValue('success')
  const warning = vi.spyOn(toast, 'warning').mockReturnValue('warning')
  const info = vi.spyOn(toast, 'info').mockReturnValue('info')
  getSettlement.mockResolvedValue({ conversation_id: 9, cards: [], wrong_questions: [], unsettled_message_count: 2 })
  const empty = { conversation_id: 9, created_cards: [], created_wrong_questions: [], retracted_card_ids: [], retracted_wrong_question_ids: [] }
  settle.mockResolvedValueOnce({ ...empty, status: 'inconclusive' })
    .mockResolvedValueOnce({ ...empty, status: 'partial', created_cards: [{ id: 6 }] })
    .mockResolvedValueOnce({ ...empty, status: 'settled' })
    .mockResolvedValueOnce({ ...empty, status: 'settled', pending_wrong_draft_ids: [12] })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><CoachSettlement /></QueryClientProvider>))
    await act(async () => host.querySelector('button')!.click())
    expect(warning).toHaveBeenCalledWith(expect.stringContaining('未获得有效判断'))
    expect(host.textContent).toContain('重新检查')
    await act(async () => retry())
    expect(warning).toHaveBeenLastCalledWith(expect.stringContaining('新增 1 条'))
    expect(host.textContent).toContain('部分内容未通过核对')
    await act(async () => retry())
    expect(info).toHaveBeenCalledWith('已检查本节对话，没有新增复习卡或错题')
    expect(success).not.toHaveBeenCalled()
    expect(host.textContent).not.toContain('重新检查')
    expect(onDraftsCreated).not.toHaveBeenCalled()
    await act(async () => host.querySelector('button')!.click())
    expect(onDraftsCreated).toHaveBeenCalledOnce()
    expect(info).toHaveBeenLastCalledWith(expect.stringContaining('1 道错题待确认'))
  } finally {
    await act(async () => root.unmount())
    client.clear()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    globals.IS_REACT_ACT_ENVIRONMENT = previous
  }
})
