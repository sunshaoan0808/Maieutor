import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, CornerUpLeft, X } from 'lucide-react'
import { tr, trf } from '../../i18n'
import { Badge, Button, IconButton, Segmented, toast } from '../../ui'
import { localDay, toLocalDay } from '../../lib/dates'
import { qk } from '../../app/queryClient'
import {
  getConversationSettlement,
  settleConversation,
  type ConversationSettlement,
  type SessionSettleResult,
} from '../../services/conversationApi'
import { listAnkiCards, retractAnkiCard, type AnkiCardItem } from '../../services/ankiApi'
import { listWrongQuestions, retractWrongQuestion, type WrongQuestionItem } from '../../services/wrongQuestionApi'
import { getApiErrorMessage } from '../../services/apiClient'
import { syncEngine } from '../../sync/SyncEngine'
import s from './settlement.module.css'

const cardKey = ['settlement', 'cards'] as const

export interface ConversationSettlementController {
  cards: ConversationSettlement['cards']
  wrongQuestions: ConversationSettlement['wrong_questions']
  unsettled: number
  settling: boolean
  lastResult: SessionSettleResult | null
  busyKey: string | null
  retractedCount: number
  loading: boolean
  failed: boolean
  reload: () => void
  handleSettle: () => Promise<void>
  handleRetractCard: (cardId: number) => Promise<void>
  handleRetractWrongQuestion: (wqId: number) => Promise<void>
}

export function useConversationSettlement({
  conversationId,
  messageCount,
  disabled,
  onDraftsCreated,
}: {
  conversationId: number | null
  messageCount: number
  disabled?: boolean
  onDraftsCreated?: () => Promise<void>
}): ConversationSettlementController {
  const qc = useQueryClient()
  const [settling, setSettling] = useState(false)
  const [result, setLastResult] = useState<SessionSettleResult | null>(null)
  const [busyKey, setBusyKey] = useState<string | null>(null)

  const activeConversationId = conversationId && conversationId > 0 ? conversationId : 0
  const lastResult = result?.conversation_id === activeConversationId ? result : null

  const settlementQuery = useQuery<ConversationSettlement>({
    queryKey: ['conversation', 'settlement', activeConversationId, messageCount],
    queryFn: () => getConversationSettlement(activeConversationId),
    enabled: activeConversationId > 0 && messageCount >= 2,
    staleTime: 15_000,
  })

  const data = settlementQuery.data
  const cards = data?.cards ?? []
  const wrongQuestions = data?.wrong_questions ?? []
  const unsettled = data?.unsettled_message_count ?? 0

  const refresh = async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ['conversation', 'settlement'] }),
      qc.invalidateQueries({ queryKey: cardKey }),
      qc.invalidateQueries({ queryKey: qk.wrongQuestions }),
      qc.invalidateQueries({ queryKey: ['review'] }),
    ])
    void syncEngine.syncAll()
  }

  const handleSettle = async () => {
    if (!activeConversationId || settling || disabled) return
    setSettling(true)
    try {
      const res = await settleConversation(activeConversationId)
      setLastResult(res)
      await refresh()
      await qc.invalidateQueries({ queryKey: ['conversation', 'chapter-handoff', activeConversationId] })

      const createdTotal = (res.created_cards?.length ?? 0) + (res.created_wrong_questions?.length ?? 0)
      const retractedTotal = (res.retracted_card_ids?.length ?? 0) + (res.retracted_wrong_question_ids?.length ?? 0)
      const pending = res.pending_wrong_draft_ids?.length ?? 0
      if (pending) void onDraftsCreated?.().catch(() => toast.info(tr('重新打开对话可查看待确认错题')))
      if (res.status === 'nothing_to_settle') {
        toast.info(tr('本节最新消息已经结算过了'))
      } else if (res.status === 'partial') {
        toast.warning(trf('本次新增 {0} 条，撤回 {1} 条。部分内容未通过核对，可重新检查。', [createdTotal, retractedTotal]))
      } else if (res.status !== 'settled') {
        toast.warning(tr('未获得有效判断，消息仍待整理。请重新检查。'))
      } else if (pending) {
        toast.info(trf('本节有 {0} 道错题待确认，请在原对话中核对', [pending]))
      } else if (createdTotal === 0 && retractedTotal === 0) {
        toast.info(tr('已检查本节对话，没有新增复习卡或错题'))
      } else if (retractedTotal > 0 && createdTotal === 0) {
        toast.success(trf('已根据你的最新澄清自动撤回 {0} 张早先误判卡', [retractedTotal]))
      } else {
        toast.success(trf('本节小结已生效：沉淀 {0} 条复习卡（可随时溯源或一键移出）', [createdTotal]))
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error, tr('生成本节小结失败，请稍后重试')))
    } finally {
      setSettling(false)
    }
  }

  const handleRetractCard = async (cardId: number) => {
    const key = `card:${cardId}`
    if (busyKey || !activeConversationId) return
    setBusyKey(key)
    try {
      await retractAnkiCard(cardId, '会话沉淀条一键标记误判')
      await refresh()
      toast.success(tr('已标记为误判并移出复习队列，后续不再重复沉淀'))
    } catch (error) {
      toast.error(getApiErrorMessage(error, tr('移出失败，请稍后重试')))
    } finally {
      setBusyKey(null)
    }
  }

  const handleRetractWrongQuestion = async (wqId: number) => {
    const key = `wq:${wqId}`
    if (busyKey || !activeConversationId) return
    setBusyKey(key)
    try {
      await retractWrongQuestion(wqId, '会话沉淀条一键标记误判')
      await refresh()
      toast.success(tr('已标记为误判并移出错题队列，后续不再重复沉淀'))
    } catch (error) {
      toast.error(getApiErrorMessage(error, tr('移出失败，请稍后重试')))
    } finally {
      setBusyKey(null)
    }
  }

  const retractedCount = (lastResult?.retracted_card_ids?.length ?? 0) + (lastResult?.retracted_wrong_question_ids?.length ?? 0)

  return {
    cards,
    wrongQuestions,
    unsettled,
    settling,
    lastResult,
    busyKey,
    retractedCount,
    loading: settlementQuery.isLoading,
    failed: settlementQuery.isError,
    reload: () => void settlementQuery.refetch(),
    handleSettle,
    handleRetractCard,
    handleRetractWrongQuestion,
  }
}

type Scope = 'session' | 'chapter' | 'today'
type Takeaway = Pick<AnkiCardItem, 'id' | 'front' | 'back' | 'distill_tier' | 'source_conversation_id' | 'evidence_message_ids' | 'created_at'>
  | Pick<WrongQuestionItem, 'id' | 'content' | 'answer' | 'source_conversation_id' | 'evidence_message_ids' | 'created_at'>

export function SettlementPanel({
  conversationId,
  chapterId,
  disabled,
  onClose,
  onSource,
  settlement: ctrl,
}: {
  conversationId: number
  chapterId: number | null
  disabled?: boolean
  onClose: () => void
  onSource: (conversationId: number, messageId: number) => void
  settlement: ConversationSettlementController
}) {
  const [scope, setScope] = useState<Scope>(chapterId ? 'chapter' : 'session')
  const cards = useQuery({
    queryKey: cardKey,
    queryFn: () => listAnkiCards('all', 0),
    enabled: scope !== 'session',
  })
  const mistakes = useQuery({
    queryKey: qk.wrongQuestions,
    queryFn: () => listWrongQuestions(),
    enabled: scope !== 'session',
  })
  const today = localDay()
  const items: Takeaway[] = scope === 'session'
    ? [...ctrl.cards, ...ctrl.wrongQuestions]
    : [...(cards.data ?? []), ...(mistakes.data ?? [])].filter(item =>
      item.source_conversation_id && !item.retracted_at && (scope === 'chapter'
        ? item.chapter_id === chapterId
        : toLocalDay(item.created_at) === today))
  items.sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))
  const loading = scope === 'session' ? ctrl.loading : cards.isLoading || mistakes.isLoading
  const failed = scope === 'session' ? ctrl.failed : cards.isError || mistakes.isError
  const reload = () => {
    if (scope === 'session') ctrl.reload()
    else {
      void cards.refetch()
      void mistakes.refetch()
    }
  }
  const { unsettled, settling, lastResult, retractedCount, handleSettle } = ctrl

  const retryNote = lastResult?.status === 'partial' ? tr('部分内容未通过核对')
    : lastResult?.status === 'inconclusive' ? tr('未获得有效判断') : null
  const retry = retryNote !== null
  return (
    <section className={s.settlementWrap} aria-label={tr('沉淀卡片')}>
      <header className={s.panelHead}>
        <strong>{tr('沉淀卡片')}</strong>
        {!loading && !failed && <span className={s.settlementMeta}>{items.length}</span>}
        <IconButton size="sm" label={tr('收起面板')} noTooltip onClick={onClose}><X /></IconButton>
      </header>
      <div className={s.scopes}>
        <Segmented<Scope> size="sm" block value={scope} onChange={setScope} ariaLabel={tr('卡片范围')}
          options={[
            { value: 'session', label: tr('当前对话') },
            ...(chapterId ? [{ value: 'chapter' as const, label: tr('本章') }] : []),
            { value: 'today', label: tr('今天') },
          ]} />
      </div>
      {scope === 'session' && (unsettled > 0 || retry) && (
        <div className={s.settlementBar}>
          <span className={s.settlementMeta}>{retryNote ?? trf('{0} 条待整理', [unsettled])}</span>
          <Button size="sm" variant="secondary" loading={settling} disabled={disabled} onClick={() => void handleSettle()}>
            {retry ? tr('重新检查') : tr('更新本节小结')}
          </Button>
        </div>
      )}

      {retractedCount > 0 && (
        <div className={s.retractBanner} role="status">
          <CheckCircle2 size={14} aria-hidden />
          <span>
            {trf('已根据后续澄清自动撤回 {0} 张早先误判卡', [retractedCount])}
            {lastResult?.retract_reason ? `：${lastResult.retract_reason}` : ''}
          </span>
        </div>
      )}

      {failed && (
        <div className={s.settlementBar} role="alert">
          <span className={s.settlementMeta}>{tr('卡片加载失败')}</span>
          <Button size="sm" variant="secondary" onClick={reload}>{tr('重试')}</Button>
        </div>
      )}
      {!items.length && !failed && (
        <p role="status" className={s.empty}>{loading ? tr('正在加载…') : tr('暂无沉淀卡片')}</p>
      )}
      {items.length > 0 && (
        <ul key={scope} className={s.settlementList}>
          {items.map(item => {
            const firstMsgId = item.evidence_message_ids?.[0]
            const card = 'front' in item
            const answer = card ? item.back : item.answer
            const selfReported = card && item.distill_tier === 'explicit_self_report'
            return (
              <li key={`${card ? 'card' : 'wq'}-${item.id}`} className={s.settledCard}>
                <Badge tone={!card ? 'danger' : selfReported ? 'warning' : 'evidence'}>
                  {!card ? tr('错题沉淀') : selfReported ? tr('自述误区对比') : tr('复习卡')}
                </Badge>
                <div className={s.settledTitle}>{card ? item.front : item.content}</div>
                {answer && <p className={s.settledPreview}>{answer}</p>}
                <div className={s.settledActions}>
                  {typeof firstMsgId === 'number' && (
                    <button
                      type="button"
                      className={s.inlineActionBtn}
                      onClick={() => onSource(item.source_conversation_id ?? conversationId, firstMsgId)}
                    >
                      <CornerUpLeft size={12} aria-hidden />
                      <span>{tr('溯源原话')}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    className={`${s.inlineActionBtn} ${s.inlineDangerBtn}`}
                    disabled={ctrl.busyKey !== null}
                    onClick={() => void (card ? ctrl.handleRetractCard(item.id) : ctrl.handleRetractWrongQuestion(item.id))}
                  >
                    <X size={12} aria-hidden />
                    <span>{tr('误判，移出')}</span>
                  </button>
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
