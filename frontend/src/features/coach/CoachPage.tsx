import { apiFetch } from '../../services/apiClient'
import type { CoachPracticeFeedback } from './PracticeFeedback'
import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { getAllProviders } from '../../services/aiSettingsApi'
import { qk } from '../../app/queryClient'
import { ConnectAIPanel } from '../onboarding/ConnectAIPanel'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { BookOpen, BookOpenCheck, Brain, CalendarPlus, Lightbulb, ListTree, MessageCircleQuestion, MessagesSquare, PanelLeft } from 'lucide-react'
import { Button, Dialog, Field, IconButton, Input, Skeleton, Textarea, toast } from '../../ui'
import { parseConversationRouteId } from '../../services/conversationRoute'
import { createNote, suggestNoteMetadata } from '../../services/noteApi'
import { mergeQuoteMetadata, type QuoteDraft } from './quoteMetadata'
import { formatMonthDay, localDay } from '../../lib/dates'
import { getLocale, trf } from '../../i18n'
import { getCurrentStudySession } from '../../services/studySessionApi'
import { usePageChrome } from '../../app/shell/shellStore'
import { useAuthStore } from '../../stores/authStore'
import { ConversationList } from './ConversationList'
import { CoachPersonaGreeting, CoachPersonaName } from './CoachPersona'
import { CoachBreakNotice } from './CoachBreakNotice'
import { CoachDependencyNotice } from './CoachDependencyNotice'
import { CoachTurn, UserTurn } from './Turns'
import { Composer, type ComposerHandle } from './Composer'
import { AddQuestionSet } from './QuestionSetCard'
import { SourceReaderPanel, type ReaderSelectionAction } from './SourceReaderPanel'
import { SideThreadDrawer } from './SideThreadDrawer'
import { createSideThread, listSideThreads, type SideThreadItem } from '../../services/sideThreadsApi'
import { syncEngine } from '../../sync/SyncEngine'
import { displayTitle } from '../materials/materialModel'
import { WriteDraftDialog } from './WriteDraftDialog'
import { useChatController } from './useChatController'
import s from './coach.module.css'

const STARTERS = [
  { icon: <Lightbulb />, title: '费曼解释', body: '我来讲一个概念，你扮演初学者追问我。', prompt: '我想用费曼法讲一个概念，请你扮演完全不懂的初学者，先听我讲，再追问我讲不清的地方。概念是：' },
  { icon: <BookOpenCheck />, title: '复习昨天', body: '根据我的错题和复习记录，先考我三题。', prompt: '根据我最近的错题和到期复习，先出 3 道主动回忆题考我，不要直接给答案。' },
  { icon: <CalendarPlus />, title: '排今天的计划', body: '按我的目标和高效时段，拆成今天能完成的任务。', prompt: '帮我把今天的计划排一下：结合我的目标、到期复习和高效时段，拆成 3 个今天能完成的任务，加入今天计划。' },
  { icon: <ListTree />, title: '理清一章资料', body: '给我当前资料的章节结构和先后顺序。', prompt: '帮我梳理当前资料的章节结构：哪些概念是先修，哪些最容易出错，我应该按什么顺序学？' },
]

export function CoachPage() {
  const params = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const routeId = parseConversationRouteId(params.conversationId)
  const practice = useQuery({
    queryKey: ['coach', 'practice-feedback', routeId],
    queryFn: () => apiFetch<CoachPracticeFeedback[]>(`/api/learner-model/practice-feedback?conversation_id=${routeId}`),
    enabled: !!routeId,
  })
  const chat = useChatController(routeId)
  const user = useAuthStore(st => st.user)
  const composerRef = useRef<ComposerHandle | null>(null)
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const pinnedToBottom = useRef(true)
  const [projectId, setProjectId] = useState<number | null>(() => {
    const raw = localStorage.getItem('chat_activeProjectId')
    return raw ? Number(raw) || null : null
  })
  const [listHidden, setListHidden] = useState(() => localStorage.getItem('mx_chat_list_hidden') === 'true')
  const [readerOpen, setReaderOpen] = useState(false)
  const [readerMaterialId, setReaderMaterialId] = useState<number | null>(null)
  const [readerPageTarget, setReaderPageTarget] = useState<{ page: number; key: number } | null>(null)
  const [readerWidthPct, setReaderWidthPct] = useState(() => {
    const saved = Number(localStorage.getItem('mx_chat_reader_width_pct'))
    return Number.isFinite(saved) && saved >= 30 && saved <= 62 ? saved : 44
  })
  const [sideOpen, setSideOpen] = useState(false)
  const [activeSideThread, setActiveSideThread] = useState<SideThreadItem | null>(null)
  const sideThreadsQuery = useQuery({
    queryKey: ['side-threads', routeId ?? 'none'],
    queryFn: () => listSideThreads({ conversationId: routeId ?? undefined, limit: 25 }),
    enabled: !!user,
    staleTime: 20_000,
  })
  const sideThreads = sideThreadsQuery.data ?? []

  const launchSideThread = async (term: string, sourceExcerpt?: string, materialId?: number | null) => {
    const cleanTerm = term.trim().slice(0, 120)
    if (!cleanTerm) return
    try {
      const created = await createSideThread({
        term: cleanTerm,
        source_excerpt: sourceExcerpt?.slice(0, 1200),
        conversation_id: routeId,
        material_id: materialId ?? (readerOpen ? readerMaterialId : null),
        inject_main_context: true,
      })
      setActiveSideThread(created)
      setSideOpen(true)
      qc.setQueryData<SideThreadItem[]>(['side-threads', routeId ?? 'none'], prev => [created, ...(prev ?? [])])
    } catch {
      toast.error('无法打开临时追问小窗，请稍后重试')
    }
  }
  const rootRef = useRef<HTMLDivElement | null>(null)
  const [context, setContext] = useState<string | null>(null)
  const [quote, setQuote] = useState<QuoteDraft | null>(null)
  const quoteSequence = useRef(0)
  const [connectAI, setConnectAI] = useState(false)
  const providers = useQuery({ queryKey: qk.providers, queryFn: getAllProviders, staleTime: 30_000 })
  const needsAI = !!providers.data && !providers.data.some(p => p.enabled && !!p.model && !!p.api_key_masked && !p.requires_key_confirmation)
  const activeStudy = useQuery({
    queryKey: qk.currentStudySession,
    queryFn: getCurrentStudySession,
    enabled: !!user,
    refetchOnWindowFocus: true,
    refetchInterval: 60_000,
  })
  const sessionId = activeStudy.data?.session?.id ?? null
  const detachKey = sessionId && user
    ? `mnemox.study-detach:${user.id}:${sessionId}:${routeId ?? 'new'}` : null
  const [detachedKey, setDetachedKey] = useState<string | null>(null)
  const detached = !!detachKey && (detachedKey === detachKey
    || (routeId !== null && sessionStorage.getItem(detachKey) === '1'))

  useEffect(() => {
    if (params.conversationId !== undefined && routeId === null) navigate('/', { replace: true })
  }, [navigate, params.conversationId, routeId])

  useEffect(() => {
    if (projectId === null) localStorage.removeItem('chat_activeProjectId')
    else localStorage.setItem('chat_activeProjectId', String(projectId))
  }, [projectId])
  useEffect(() => localStorage.setItem('mx_chat_list_hidden', String(listHidden)), [listHidden])
  useEffect(() => localStorage.setItem('mx_chat_reader_width_pct', String(readerWidthPct)), [readerWidthPct])

  const openReaderWithMaterial = (matId?: number | null, page?: number | null) => {
    if (matId && matId > 0) setReaderMaterialId(matId)
    if (page && page >= 1) setReaderPageTarget({ page, key: Date.now() })
    setReaderOpen(true)
    if (typeof window !== 'undefined' && window.innerWidth <= 1220) setListHidden(true)
  }

  const startResizeReader = (startX: number) => {
    const container = rootRef.current
    if (!container) return
    const totalWidth = container.getBoundingClientRect().width
    if (totalWidth <= 0) return
    const startPct = readerWidthPct
    const onMove = (e: MouseEvent) => {
      const deltaPct = ((startX - e.clientX) / totalWidth) * 100
      setReaderWidthPct(Math.round(Math.max(30, Math.min(62, startPct + deltaPct))))
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  // A new chat launched from a sidebar project must use that project's ID.
  // Clear the navigation hint after applying it so future plain chats do not
  // accidentally inherit a previously selected project.
  useEffect(() => {
    const value = searchParams.get('project_id')
    if (value === null || routeId !== null) return
    if (value !== 'none' && (!/^\d+$/.test(value) || Number(value) <= 0)) return
    setProjectId(value === 'none' ? null : Number(value))
    const next = new URLSearchParams(searchParams)
    next.delete('project_id')
    setSearchParams(next, { replace: true })
  }, [routeId, searchParams, setSearchParams])

  // Onboarding can prefill the first question without sending it.
  useEffect(() => {
    const draft = searchParams.get('draft')
    if (!draft) return
    composerRef.current?.fill(draft)
    const next = new URLSearchParams(searchParams)
    next.delete('draft')
    setSearchParams(next, { replace: true })
  }, [searchParams, setSearchParams])

  // Open right-side source reader directly via /?material_id=123&reader=1
  useEffect(() => {
    const wantReader = searchParams.get('reader') === '1'
    const sourceId = Number(searchParams.get('material_id'))
    const hasAsk = Boolean(searchParams.get('ask'))
    if (!wantReader || hasAsk) return
    openReaderWithMaterial(Number.isSafeInteger(sourceId) && sourceId > 0 ? sourceId : null)
    const next = new URLSearchParams(searchParams)
    next.delete('reader')
    next.delete('material_id')
    setSearchParams(next, { replace: true })
  }, [searchParams, setSearchParams])

  // Handoff from 今天 / command palette: /?ask=…&context=…
  useEffect(() => {
    const ask = searchParams.get('ask')
    if (!ask) return
    const ctx = searchParams.get('context')
    const sourceId = Number(searchParams.get('material_id'))
    const materialIds = Number.isSafeInteger(sourceId) && sourceId > 0
      ? [sourceId] : undefined
    if (materialIds && searchParams.get('reader') === '1') {
      openReaderWithMaterial(materialIds[0])
    }
    setContext(ctx)
    const next = new URLSearchParams(searchParams)
    next.delete('ask')
    next.delete('context')
    next.delete('material_id')
    next.delete('reader')
    setSearchParams(next, { replace: true })
    const text = ctx ? `关于「${ctx}」：${ask}` : ask
    // A material handoff must bind its owner-checked ID, not just a title.
    void chat.send(text, { projectId, materialIds })
  }, [])

  usePageChrome({
    title: '教练对话',
    bare: true,
    titleActions: (
      <>
      <CoachPersonaName />
      <IconButton
        label={sideOpen ? '关闭临时追问小窗' : '打开临时追问小窗'}
        onClick={() => {
          if (sideOpen) {
            setSideOpen(false)
          } else {
            if (!activeSideThread && sideThreads.length > 0) setActiveSideThread(sideThreads[0])
            setSideOpen(true)
          }
        }}
      >
        <MessageCircleQuestion />
      </IconButton>
      <IconButton
        label={readerOpen ? '关闭精读原文' : '打开精读原文'}
        onClick={() => (readerOpen ? setReaderOpen(false) : openReaderWithMaterial())}
      >
        <BookOpen />
      </IconButton>
      <IconButton label={listHidden ? '显示对话列表' : '隐藏对话列表'} onClick={() => setListHidden(v => !v)} className="mx-hide-compact">
        <PanelLeft />
      </IconButton>
      </>
    ),
  })

  // Stick to bottom while streaming unless the learner scrolled up.
  useEffect(() => {
    const el = scrollRef.current
    if (!el || !pinnedToBottom.current) return
    el.scrollTop = el.scrollHeight
  }, [chat.messages.length, chat.streaming])

  const lastAssistant = useMemo(() => {
    for (let i = chat.messages.length - 1; i >= 0; i--) if (chat.messages[i].role === 'assistant') return i
    return -1
  }, [chat.messages])

  const empty = chat.messages.length === 0 && !chat.busy && !chat.loadingConversation

  const beginQuote = (content: string, context?: string) => {
    const version = ++quoteSequence.current
    setQuote({
      title: trf('对话摘录 {0}', [formatMonthDay(localDay())]),
      content, tags: ['对话摘录'], saving: false,
      metadataLoading: true, titleEdited: false, tagsEdited: false,
    })
    void suggestNoteMetadata(content, context).then(suggested => {
      if (version === quoteSequence.current)
        setQuote(prev => prev ? mergeQuoteMetadata(prev, suggested) : null)
    }).catch(() => setQuote(prev => prev && version === quoteSequence.current ? { ...prev, metadataLoading: false } : prev))
  }

  const saveQuote = async () => {
    if (!quote) return
    if (!quote.title.trim() || !quote.content.trim()) {
      toast.warning('标题和内容都不能为空')
      return
    }
    setQuote({ ...quote, saving: true })
    const created = await createNote({
      title: quote.title.trim(), content: quote.content.trim(), note_type: 'summary',
      tags: quote.tags.map(t => t.trim()).filter(Boolean).slice(0, 8),
    })
    if (created) {
      toast.success('已摘录到笔记', { actions: [{ label: '打开笔记', onClick: () => navigate('/notes') }] })
      setQuote(null)
    } else {
      toast.error('创建笔记失败，请稍后重试')
      setQuote(q => (q ? { ...q, saving: false } : q))
    }
  }

  const formatSelectionPrefix = ({ text, material, page }: ReaderSelectionAction) => {
    const title = displayTitle(material.title)
    const loc = page ? `（第 ${page} 页）` : ''
    return `关于《${title}》${loc}的这段原文：\n> ${text}\n\n`
  }

  return (
    <div
      ref={rootRef}
      className={s.root}
      data-list={listHidden ? 'hidden' : undefined}
      data-reader={readerOpen ? 'open' : undefined}
      style={{ '--mx-reader-width': `${readerWidthPct}%` } as CSSProperties}
    >
      <CoachDependencyNotice userId={user?.id} />
      <ConversationList
        activeId={routeId}
        projectId={projectId}
        onProjectChange={setProjectId}
        onNew={() => {
          navigate('/')
          composerRef.current?.focus()
        }}
      />

      <section className={s.thread} aria-label="对话">
        <div
          ref={scrollRef}
          className={s.scroller}
          onScroll={e => {
            const el = e.currentTarget
            pinnedToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 96
          }}
        >
          <CoachBreakNotice userId={user?.id} />
          {chat.loadingConversation ? (
            <div className={s.stream} aria-busy="true">
              <Skeleton width="40%" height={40} radius={14} style={{ marginLeft: 'auto' }} />
              <Skeleton height={16} style={{ marginTop: 28 }} />
              <Skeleton height={16} width="88%" style={{ marginTop: 10 }} />
              <Skeleton height={16} width="72%" style={{ marginTop: 10 }} />
            </div>
          ) : empty ? (
            <div className={s.hero}>
              <p className={s.heroKicker}>教练对话</p>
              <h1 className={s.heroTitle}><CoachPersonaGreeting /></h1>
              <p className={s.heroLead}>
                教练读得到你的资料、笔记、错题和复习记录。它会先追问你，再给出带来源的解释；要写入的内容都会先给你看草案。
              </p>
              <div className={s.starters}>
                {STARTERS.map(st => (
                  <button key={st.title} type="button" className={s.starter} onClick={() => composerRef.current?.fill(st.prompt)}>
                    {st.icon}
                    <span>
                      <span className={s.starterTitle}>{st.title}</span>
                      <span className={s.starterBody}>{st.body}</span>
                    </span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className={s.stream} aria-live="polite" aria-busy={chat.busy}>
              {chat.messages.map((m, i) =>
                m.role === 'user' ? (
                  <UserTurn key={i} message={m} disabled={chat.busy} onEdit={next => void chat.editAndResend(i, next)} />
                ) : (
                  <CoachTurn
                    key={m.id ?? i}
                    questionSets={user && m.id ? {
                      userId: user.id, messageId: m.id, blocks: m.ui_blocks,
                      onAppend: (text, source) => composerRef.current?.appendDraft(text, source) ?? false,
                    } : undefined}
                    practiceFeedback={m.turn_id ? practice.data?.filter(row => row.turn_id === m.turn_id) : undefined}
                content={m.content}
                    status={m.status}
                    failure={m.failure}
                    runId={m.turn_id}
                    conversationId={routeId}
                    onResumed={chat.refreshConversation}
                    memoryEvents={m.memory_events}
                    drafts={m.drafts}
                    last={i === lastAssistant && !chat.busy}
                    context={m.process?.length ? { memories: [], notes: [], web: [], materials: [], process: m.process, execution: m.execution, drafts: m.drafts || [], stopReason: m.stop_reason } : i === lastAssistant && !chat.busy ? chat.turn : undefined}
                    onRegenerate={chat.busy ? undefined : () => void chat.regenerate(i)}
                    onBranch={chat.busy ? undefined : () => void chat.branchAt(i)}
                    onQuote={() => beginQuote(m.content, chat.messages.slice(0, i).reverse().find(turn => turn.role === 'user')?.content)}
                    onSideAsk={(term, excerpt) => void launchSideThread(term, excerpt)}
                    onOpenMaterial={(matId, page) => openReaderWithMaterial(matId, page)}
                    onImportRoadmap={() => navigate('/roadmap', { state: { roadmapOutline: m.content } })}
                    onOpenRoadmapDraft={path => navigate(path)}
                    onConnectAI={() => setConnectAI(true)}
                  />
                ),
              )}
              {chat.busy && <CoachTurn content={chat.streaming || '思考中…'} streaming context={chat.turn}
                runId={chat.turn.execution?.runId} conversationId={routeId}
                drafts={chat.turn.drafts} />}
            </div>
          )}
        </div>

        {needsAI && (
          <div role="status" style={{ display: 'flex', justifyContent: 'space-between', gap: 12,
            padding: '8px 14px', alignItems: 'center', fontSize: 13 }}>
            <span>还没连接 AI · 可以先浏览资料、复习或专注</span>
            <Button size="sm" onClick={() => setConnectAI(true)}>粘贴 Key 连接</Button>
          </div>
        )}
        {sessionId && !detached && (
          <div role="status" style={{ display: 'flex', alignItems: 'center', gap: 8,
            padding: '7px 15px', fontSize: 12, borderTop: '1px solid var(--mx-border)' }}>
            <BookOpenCheck size={15} aria-hidden />
            <span>{getLocale() === 'en-US'
              ? `Studying: ${activeStudy.data?.task?.title ?? ''} · ${Math.floor((activeStudy.data?.elapsed_seconds ?? 0) / 60)} min`
              : `正在学：${activeStudy.data?.task?.title ?? ''} · ${Math.floor((activeStudy.data?.elapsed_seconds ?? 0) / 60)} 分钟`}</span>
            <button type="button" aria-label={getLocale() === 'en-US'
              ? "Don't count this chat toward the session" : '这次对话不计入这段学习'}
              title={getLocale() === 'en-US'
                ? "Don't count this chat toward the session" : '这次对话不计入这段学习'}
              onClick={() => {
                if (!detachKey) return
                if (routeId !== null) sessionStorage.setItem(detachKey, '1')
                setDetachedKey(detachKey)
              }} style={{ marginLeft: 'auto' }}>
              <span aria-hidden>×</span>
            </button>
          </div>
        )}
        {routeId && chat.questionSetsAvailable && !chat.busy && !chat.writeBusy && (
          <AddQuestionSet key={'question-set-' + routeId} conversationId={routeId} refresh={chat.refreshConversation} />
        )}
        <Composer
          key={user?.id}
          ref={composerRef}
          userId={user?.id}
          conversationId={routeId}
          busy={chat.busy || chat.writeBusy}
          streaming={chat.busy}
          onStop={chat.stop}
          context={context ? { label: context, onRemove: () => setContext(null) } : null}
          onImportRoadmap={text => navigate('/roadmap', { state: { roadmapOutline: text } })}
          onSubmit={v =>
            chat.sendDraft(context && chat.messages.length === 0 ? `关于「${context}」：${v.text}` : v.text, {
              images: v.images,
              providerName: v.providerName,
              model: v.model,
              webSearch: v.webSearch,
              skillId: v.skillId,
              projectId,
              materialIds: readerOpen && readerMaterialId ? [readerMaterialId] : undefined,
              excludeStudySession: detached,
            })
          }
        />
      </section>

      {readerOpen && (
        <div className={s.readerPane}>
          <SourceReaderPanel
            materialId={readerMaterialId}
            targetPage={readerPageTarget?.page ?? null}
            targetPageKey={readerPageTarget?.key}
            onSelectMaterial={id => {
              setReaderMaterialId(id)
              setReaderPageTarget(null)
            }}
            onClose={() => setReaderOpen(false)}
            onOpenInLibrary={id => navigate(id > 0 ? `/materials?id=${id}` : '/materials?upload=1')}
            onAskSelection={payload => {
              composerRef.current?.fill(`${formatSelectionPrefix(payload)}请帮我解释这段内容：`)
              composerRef.current?.focus()
            }}
            onDeepReadSelection={payload => {
              void chat.send(`${formatSelectionPrefix(payload)}请带我精读这段原文，拆解核心论点、隐含前提和关键术语。`, {
                projectId,
                materialIds: [payload.material.id],
                skillId: 'deepread',
                excludeStudySession: detached,
              })
            }}
            onQuoteSelection={payload => {
              const title = displayTitle(payload.material.title)
              beginQuote(payload.text, payload.page ? `${title} 第 ${payload.page} 页` : title)
            }}
            onSideAskSelection={payload => {
              const term = payload.text.length <= 48 ? payload.text : payload.text.slice(0, 48)
              void launchSideThread(term, payload.text, payload.material.id)
            }}
            onQuickSkill={(skillId, material) => {
              const title = displayTitle(material.title)
              const prompt = skillId === 'mindmap'
                ? `请为《${title}》生成一份结构化的核心知识思维导图，并标出最关键的阅读主干。`
                : `请带我精读《${title}》，先梳理核心问题与论证框架，再逐层深入。`
              void chat.send(prompt, {
                projectId,
                materialIds: [material.id],
                skillId,
                excludeStudySession: detached,
              })
            }}
            onResizeStart={startResizeReader}
          />
        </div>
      )}

      <SideThreadDrawer
        open={sideOpen}
        active={activeSideThread}
        threads={sideThreads}
        onSelect={setActiveSideThread}
        onUpdated={next => {
          setActiveSideThread(next)
          qc.setQueryData<SideThreadItem[]>(['side-threads', routeId ?? 'none'], prev =>
            (prev ?? []).some(t => t.id === next.id)
              ? (prev ?? []).map(t => (t.id === next.id ? next : t))
              : [next, ...(prev ?? [])],
          )
        }}
        onDeleted={id => {
          const remaining = sideThreads.filter(t => t.id !== id)
          qc.setQueryData<SideThreadItem[]>(['side-threads', routeId ?? 'none'], remaining)
          setActiveSideThread(remaining[0] ?? null)
          if (remaining.length === 0) setSideOpen(false)
        }}
        onClose={() => setSideOpen(false)}
        onAnkiCreated={() => {
          void syncEngine.syncAll()
          void qc.invalidateQueries({ queryKey: ['side-threads', 'pending-anki'] })
        }}
      />

      <Dialog open={connectAI} onOpenChange={setConnectAI} title="连接 AI" width={38}>
        <ConnectAIPanel onConnected={() => setConnectAI(false)} onSkip={() => setConnectAI(false)} />
      </Dialog>

      <WriteDraftDialog
        draft={chat.writeDraft}
        busy={chat.writeBusy}
        onChange={chat.setWriteDraft}
        onCancel={chat.cancelWrite}
        onConfirm={() => chat.writeDraft && void chat.confirmWrite(chat.writeDraft, projectId)}
      />

      <Dialog
        open={!!quote}
        onOpenChange={v => !v && !quote?.saving && setQuote(null)}
        width={38}
        title="摘录到笔记"
        description="把这段回答保存成一条笔记，之后教练回答时也能引用它。"
        footer={
          <>
            <Button variant="ghost" onClick={() => setQuote(null)} disabled={quote?.saving}>
              取消
            </Button>
            <Button variant="primary" loading={quote?.saving} onClick={() => void saveQuote()} icon={<Brain />}>
              保存为笔记
            </Button>
          </>
        }
      >
        {quote && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <Field label="标题" htmlFor="quote-title">
              <Input id="quote-title" value={quote.title} onChange={e => setQuote({ ...quote, title: e.target.value, titleEdited: true })} />
            </Field>
            <Field label="标签（使用逗号分隔，最多8个）" htmlFor="quote-tags">
              <Input id="quote-tags" value={quote.tags.join('，')} onChange={e => setQuote({
                ...quote, tags: e.target.value.split(/[,，]/).slice(0, 8), tagsEdited: true,
              })} />
            </Field>
            {quote.metadataLoading && <small role="status">正在推荐标题与标签…（可以直接修改）</small>}
            <Field label="内容" htmlFor="quote-content">
              <Textarea id="quote-content" reading autoGrow maxHeight={360} value={quote.content} onChange={e => setQuote({ ...quote, content: e.target.value })} />
            </Field>
          </div>
        )}
      </Dialog>
    </div>
  )
}

export const CoachPageIcon = MessagesSquare
