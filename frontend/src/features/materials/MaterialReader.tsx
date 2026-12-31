import { tr, trf } from '../../i18n'
import { Suspense, lazy, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useQuery } from '@tanstack/react-query'
import { qk, queryClient } from '../../app/queryClient'
import { useRightRailObstruction } from '../../app/shell/shellStore'
import { getCurrentStudySession } from '../../services/studySessionApi'
import { createSideThread } from '../../services/sideThreadsApi'
import { createNote } from '../../services/noteApi'
import { uploadImage } from '../../services/imageApi'
import { stagePendingCoachImages } from '../../services/chatSession'
import { ChapterQuizDialog } from '../learning/ChapterQuizDialog'
import {
  BookDistillationBar,
  ChapterDistillationBar,
  DistillationTogglePill,
  useMaterialDistillation,
} from './DistillationProgressBar'
import { SelectionPopover, type SelectionPopoverAction, type SelectionTarget } from '../coach/SelectionPopover'
import { reflowPdfText } from './pdfText'
import { EpubReader } from './epub/EpubReader'
import { useCompanion } from '../companion/companionStore'
import { useNavigate, useSearchParams } from 'react-router-dom'
import {
  ArrowLeft,
  Bookmark,
  BookOpenText,
  CalendarDays,
  Check,
  ChevronDown,
  Eye,
  FileText,
  FolderKanban,
  GraduationCap,
  Highlighter,
  Languages,
  ListTree,
  MessageCircleQuestion,
  MessageSquareText,
  MoreHorizontal,
  NotebookPen,
  Pencil,
  RefreshCw,
  Save,
  Search,
  Sparkles,
  Square,
  Stethoscope,
  StickyNote,
  Trash2,
  Undo2,
  Volume2,
} from 'lucide-react'
import {
  ActionStrip,
  Button,
  Confirm,
  Empty,
  IconButton,
  InlineEditableTitle,
  Menu,
  Notice,
  Segmented,
  Skeleton,
  SplitAction,
  Tooltip,
  toast,
} from '../../ui'
import { ImageLightbox } from '../../ui/ImageLightbox'
import { createPortal } from 'react-dom'
import { PdfCanvasViewer } from './PdfCanvasViewer'
import { useSpeech } from './useSpeech'
import { useReadingHeartbeat } from './useReadingHeartbeat'
import { ScannedPdfOcrBar } from './ScannedPdfOcrBar'
import { ExtractionReportPanel } from './ExtractionReportPanel'
import { PosterPreviewDialog } from './PosterPreviewDialog'
import { HighlightLayer, scrollContainerToCharOffset } from './HighlightLayer'
import { ReaderMarksPanel } from './ReaderMarksPanel'
import { encodeLocator, normalizeRects, parseLocator } from './readerLocator'
import type { EpubJumpTarget, EpubLocation, EpubSelection } from './epub/EpubReader'
import type { EpubMarkPaint } from './epub/epubMarks'
import type { PdfPageMark } from './PdfCanvasViewer'
import { materialFileUrl, materialPreviewPdfUrl, updateMaterialDocRole, type MaterialDocRole, type MaterialItem } from '../../services/materialApi'
import type { MaterialSearchHit } from '../../services/materialSearchApi'
import { isEnglishDominantText } from '../../services/materialTranslationApi'
import { deleteInsight, listInsights, type MaterialInsight } from '../../services/insightApi'
import { MaterialSearchPanel } from './MaterialSearchPanel'
import { MaterialTranslationPanel } from './MaterialTranslationPanel'
import type { ChatProject } from '../../services/conversationApi'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  createHighlight,
  deleteHighlight,
  listHighlights,
  type MaterialHighlight,
} from '../../services/highlightApi'
import {
  createAnnotation,
  createBookmark,
  deleteAnnotation,
  deleteBookmark,
  getReadingProgress,
  listAnnotations,
  listBookmarks,
  saveReadingProgress,
  updateAnnotation,
  type MaterialAnnotation,
  type MaterialBookmark,
  type MaterialProgress,
} from '../../services/readerStateApi'
import type { LearningAnalysisResponse } from '../../services/learningApi'
import { useAuthStore } from '../../stores/authStore'
import { PlanProposalSheet } from '../learning/PlanProposalSheet'
import { StudyBar } from './StudyBar'
import { getLocale } from '../../i18n'
import { shortDate } from '../../lib/dates'
import { DOC_ROLE_OPTIONS, KIND_META, displayTitle, docRoleLabel, formatCount, kindOf, normalizeDocRole, outlineOf, readinessOf, readingMinutes, stripLeadingTitle, textLength, type OutlineEntry } from './materialModel'
import { buildMaterialTitle, parseMaterialPath } from './folderDrop'
import { anchorDrifted, buildReadingAnchor, deviceId, relocateOffset } from './readingAnchor'
import { useMaterialDetail } from './useMaterials'
import {
  highlightSearchHit,
  measureReadingPosition,
  normalizeMatchText,
  readEpubSection,
  scrollReaderToOffset,
  scrollToOutlineEntry,
  speechHighlightRange,
  writeEpubSection,
} from './readerUtils'
import { useMaterialTextSelection } from './useMaterialTextSelection'
import { MaterialText, Outline, ProjectsDialog, StatusIcon } from './readerParts'
import s from './materials.module.css'

export { speechHighlightRange } from './readerUtils'

const MarkdownLiveEditor = lazy(() =>
  import('../../ui/MarkdownLiveEditor').then(m => ({ default: m.MarkdownLiveEditor })),
)

/** Longest text rendered at once; beyond this the reader offers to show more. */
const RENDER_CHUNK = 60_000
/** Reading progress is written once the reader has been still for this long. */
const PROGRESS_SAVE_DELAY = 1500

interface ReaderProps {
  material: MaterialItem
  projects: ChatProject[]
  /** Whether an embedding model is configured, so a semantic index can be built. */
  semanticAvailable: boolean
  initialEditing?: boolean
  onBack: () => void
  onRemove: (m: MaterialItem) => Promise<void>
  onRetryIndex: (m: MaterialItem) => Promise<void>
  onSetProjects: (m: MaterialItem, ids: number[]) => Promise<void>
  onStartLearning: (m: MaterialItem) => Promise<LearningAnalysisResponse>
  onSave?: (m: MaterialItem, data: { title?: string; content?: string }) => Promise<MaterialItem>
  onConsumedInitialEdit?: () => void
  onSearchContent?: (query: string) => void
}

export const MaterialReader = memo(function MaterialReader({
  material,
  projects,
  semanticAvailable,
  initialEditing = false,
  onBack,
  onRemove,
  onRetryIndex,
  onSetProjects,
  onStartLearning,
  onSave,
  onConsumedInitialEdit,
  onSearchContent,
}: ReaderProps) {
  const navigate = useNavigate()
  const [routeParams] = useSearchParams()
  const linkedTaskId = Number(routeParams.get('task'))
  const linkedChapterId = Number(routeParams.get('chapter'))
  const validLinkedTask = Number.isSafeInteger(linkedTaskId) && linkedTaskId > 0
  const validLinkedChapter = Number.isSafeInteger(linkedChapterId) && linkedChapterId > 0
  const { detail, chapters } = useMaterialDetail(material.id)
  const [removing, setRemoving] = useState(false)
  const [quizChapterId, setQuizChapterId] = useState<number | null>(null)
  const [readingChapterId, setReadingChapterId] = useState<number | null>(null)
  const [translationOpen, setTranslationOpen] = useState(false)
  const currentStudy = useQuery({queryKey: qk.currentStudySession, queryFn: getCurrentStudySession})
  const [projectsOpen, setProjectsOpen] = useState(false)
  const [learning, setLearning] = useState(false)
  const [proposalId, setProposalId] = useState<number | null>(null)
  const [savedProposalId, setSavedProposalId] = useState<number | null>(null)
  const [studyResult, setStudyResult] = useState<LearningAnalysisResponse | null>(null)
  const [alreadyPlanned, setAlreadyPlanned] = useState(false)
  const [nextStudyRoute, setNextStudyRoute] = useState<string | null>(null)
  const [retrying, setRetrying] = useState(false)
  const [imageLightboxOpen, setImageLightboxOpen] = useState(false)
  const [pdfChoice, setPdfChoice] = useState<{ materialId: number; mode: 'text' | 'pdf' } | null>(null)
  // EPUB 章节进度：B3 后端 reading_state 落地前先存本地（只记章节序号，不记滚动位置）
  const [epubSection, setEpubSection] = useState(() => readEpubSection(material.id))
  useEffect(() => {
    setEpubSection(readEpubSection(material.id))
  }, [material.id])
  const [currentPdfPage, setCurrentPdfPage] = useState(1)
  // EPUB / PDF 画布的跨视图定位：书签、高亮、批注在 iframe 与画布里没有
  // 「字符偏移」这回事，统一走 locator（EPUB CFI/spine、PDF 页码+矩形）。
  const [epubTotal, setEpubTotal] = useState(0)
  const [pdfTotal, setPdfTotal] = useState(0)
  const [epubJump, setEpubJump] = useState<EpubJumpTarget | null>(null)
  const [epubSelection, setEpubSelection] = useState<EpubSelection | null>(null)
  const epubLocationRef = useRef<EpubLocation>({ spine: 0, fraction: 0, cfi: null })
  /** Page to reopen at when the last write came from the PDF viewer. */
  const [insights, setInsights] = useState<MaterialInsight[]>([])
  const [pdfResumePage, setPdfResumePage] = useState<number | null>(null)
  const [pdfResumeKey, setPdfResumeKey] = useState(0)
  const pdfProgressTimerRef = useRef(0)
  const [docRoleChoice, setDocRoleChoice] = useState<{ materialId: number; role: MaterialDocRole } | null>(null)
  const [updatingRole, setUpdatingRole] = useState(false)
  const [distillPanelChoice, setDistillPanelChoice] = useState<{ materialId: number; open: boolean } | null>(null)
  const isImageFile = /\.(png|jpe?g|webp|gif|bmp|svg)$/i.test(material.file_path || material.title || '') || material.file_type === 'image'
  const distillOverview = useMaterialDistillation(!isImageFile ? material.id : null)
  const distillIsActive = Boolean(
    distillOverview.data?.progress?.book?.status === 'running'
    || distillOverview.data?.progress?.book?.status === 'queued',
  )
  const distillExpanded =
    distillPanelChoice?.materialId === material.id
      ? distillPanelChoice.open
      : distillIsActive
  const [limit, setLimit] = useState(RENDER_CHUNK)
  const [pendingJump, setPendingJump] = useState<{ entry: OutlineEntry; nonce: number } | null>(null)
  const jumpNonceRef = useRef(0)
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const articleRef = useRef<HTMLElement | null>(null)
  const [highlights, setHighlights] = useState<MaterialHighlight[]>([])
  const [bookmarks, setBookmarks] = useState<MaterialBookmark[]>([])
  const [annotations, setAnnotations] = useState<MaterialAnnotation[]>([])
  const [marksOpen, setMarksOpen] = useState(false)
  const [resume, setResume] = useState<MaterialProgress | null>(null)
  const [pendingOffset, setPendingOffset] = useState<{ offset: number; nonce: number } | null>(null)
  const offsetNonceRef = useRef(0)
  const progressTimerRef = useRef(0)
  const lastProgressRef = useRef<{ offset: number; percent: number } | null>(null)
  const [annotationDraft, setAnnotationDraft] = useState<{
    quote: string
    top: number
    left: number
    placement: 'top' | 'bottom'
    /** EPUB/PDF 画布场景没有字符偏移，批注定位走 locator */
    locator?: string | null
  } | null>(null)
  const [annotationBody, setAnnotationBody] = useState('')
  const [annotationSaving, setAnnotationSaving] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [tocOpen, setTocOpen] = useState(false)
  const [reportOpen, setReportOpen] = useState(false)
  const [posterOpen, setPosterOpen] = useState(false)
  const [pendingSearch, setPendingSearch] = useState<{ hit: MaterialSearchHit; query: string; nonce: number } | null>(null)
  const searchNonceRef = useRef(0)
  const searchEffectRef = useRef<{ cleanup: () => void; timer: number } | null>(null)
  /** Timestamp of the last user-driven scroll, so speech highlighting does not fight it. */
  const lastManualScrollRef = useRef(0)

  const quiz = () => {
    const available = chapters.data ?? []
    const active = currentStudy.data?.task?.material_id === material.id ? currentStudy.data.session?.chapter_id : null
    const selected = available.find(ch => ch.id === active)
      ?? available.find(ch => ch.id === readingChapterId)
      ?? available.find(ch => validLinkedChapter && ch.id === linkedChapterId)
      ?? available.find(ch => (ch.mastery_level == null || ch.mastery_level < 80))
      ?? available[0]
    if (selected) { setQuizChapterId(selected.id); return }
    const en = getLocale() === 'en-US'
    toast.info(en ? 'No chapter is available. Continue in coach chat; this will not change review dates.' : '暂无可测章节，将在教练聊天中练习，不会改变复习排期。')
    ask(en ? 'Give me three recall questions about this material, one at a time. This chat practice does not change scheduled reviews.' : '根据这份资料出3道主动回忆题，一题一题来。这次聊天练习不会改变正式复习排期。')
  }

  const kind = kindOf(material)
  const fileType = detail.data?.file_type ?? material.file_type
  const showExtractionReport = !fileType || String(fileType).toLowerCase() === 'pdf'
  const parsedPath = useMemo(() => parseMaterialPath(material.title), [material.title])
  const leafTitle = displayTitle(parsedPath.name)
  const title = displayTitle(material.title)
  const raw = detail.data?.content ?? material.content ?? ''
  const isEditableDoc = (kind === 'md' || kind === 'txt') && Boolean(onSave)
  const [editing, setEditing] = useState(() => Boolean(initialEditing && isEditableDoc))
  const [draftTitle, setDraftTitle] = useState(leafTitle)
  const [draftContent, setDraftContent] = useState(raw)
  const [saving, setSaving] = useState(false)
  const lastSyncedRawRef = useRef(raw)
  const lastSyncedTitleRef = useRef(leafTitle)
  const dirty = isEditableDoc && (draftTitle.trim() !== leafTitle || draftContent !== raw)
  // Keep user-uploaded Markdown 100% verbatim (never silently strip their leading # heading).
  // PDF extractions are page transcriptions, not opaque text: the extractor inserts
  // ``[第 N 页]`` markers and ``![](pdf_images/…)`` figure refs. Rendering them as plain
  // text (the old behaviour) printed the markdown syntax verbatim and hid every figure.
  const pdfHasStructure = kind === 'pdf' && /!\[|\[第\s*\d+\s*页\]|^#{1,3}\s/m.test(raw)
  const isMarkdown =
    kind === 'md' || kind === 'html' || kind === 'docx' || kind === 'pptx' || kind === 'epub' || pdfHasStructure
  const content = useMemo(() => {
    const base = isMarkdown && kind !== 'md' ? stripLeadingTitle(raw, material.title) : raw
    if (kind !== 'pdf') return base
    // PDF extraction yields one visual line per newline; join them back into paragraphs.
    return reflowPdfText(base)
  }, [isMarkdown, raw, material.title, kind])
  const translationEligible = useMemo(() => isEnglishDominantText(raw), [raw])
  useEffect(() => {
    setTranslationOpen(false)
  }, [material.id])
  // Prefer the continuously polled retrieval_projection from the shelf list so
  // indexing progress and completion reflect immediately instead of waiting on
  // the 5-minute detail cache.
  const latestProjection = material.retrieval_projection ?? detail.data?.retrieval_projection
  const parseStatus = detail.data?.content_status ?? material.content_status ?? ''
  const parsing = parseStatus === 'pending' || parseStatus === 'extracting'
  const refetchDetail = detail.refetch
  useEffect(() => {
    if (!parsing) return
    const timer = window.setInterval(() => { void refetchDetail() }, 3000)
    return () => window.clearInterval(timer)
  }, [parsing, refetchDetail])
  const ready = readinessOf(
    {
      title: material.title,
      file_type: detail.data?.file_type ?? material.file_type,
      content_status: parseStatus,
      retrieval_projection: latestProjection,
    },
    semanticAvailable,
  )
  const outline = useMemo(() => (isMarkdown ? outlineOf(content) : []), [content, isMarkdown])
  // 正文指纹只有在校验历史进度时才需要，按 content 缓存，避免每次滚动都重算。
  const resumeDrifted = useMemo(() => anchorDrifted(content, resume), [content, resume])
  const pdfHeadingIds = useMemo(
    () => (kind === 'pdf' ? outline.map(entry => entry.id).filter((id): id is string => Boolean(id)) : []),
    [kind, outline],
  )
  useRightRailObstruction(!editing && outline.length >= 2)
  const showReadinessStrip =
    ready.key === 'indexing'
    || ready.canRetry
    || ready.tone === 'danger'
    || ready.tone === 'warning'
  const readinessStripRef = useRef<HTMLDivElement | null>(null)
  useLayoutEffect(() => {
    if (ready.key !== 'indexing') return
    const bar = readinessStripRef.current?.querySelector('[role="progressbar"]')
    if (bar && !bar.getAttribute('aria-label')) {
      bar.setAttribute('aria-label', '语义索引进度')
    }
  }, [ready.key, ready.progress?.percent])
  const shown = content.length > limit ? content.slice(0, limit) : content
  // No extraction is not a failure to read the original (e.g. scanned PDFs).
  // Default PDF and Word/PPT documents to original-layout preview so formulas, figures,
  // and page layout match the source document 1:1 (with seamless fallback to extracted text).
  const hasOriginalPreview = kind === 'pdf' || kind === 'docx' || kind === 'pptx'
  const pdfViewMode = pdfChoice?.materialId === material.id
    ? pdfChoice.mode
    : hasOriginalPreview
      ? 'pdf'
      : 'text'
  const setPdfViewMode = (mode: 'text' | 'pdf') => setPdfChoice({ materialId: material.id, mode })
  const {
    supported: speechSupported,
    speaking: speechSpeaking,
    speak: speakText,
    stop: stopSpeech,
    currentSentence: speechSentence,
  } = useSpeech()
  // 切材料、切视图或进入编辑时，上一段朗读必须停下，不能串台。
  useEffect(() => {
    stopSpeech()
  }, [material.id, pdfViewMode, editing, stopSpeech])

  const readingMode: 'text' | 'pdf' | 'epub' =
    kind === 'epub' ? 'epub' : hasOriginalPreview && pdfViewMode === 'pdf' ? 'pdf' : 'text'
  const readingActive =
    !parsing
    && !editing
    && (content.trim().length > 0
      || kind === 'epub'
      || kind === 'image'
      || (hasOriginalPreview && pdfViewMode === 'pdf'))
  useReadingHeartbeat(material.id, readingMode, readingActive)

  // Track manual scrolling so auto-following the spoken sentence does not
  // yank the page back within two seconds of the reader scrolling themselves.
  useEffect(() => {
    const markManualScroll = () => {
      lastManualScrollRef.current = Date.now()
    }
    window.addEventListener('scroll', markManualScroll, true)
    return () => window.removeEventListener('scroll', markManualScroll, true)
  }, [])

  useEffect(() => {
    const registry = typeof CSS !== 'undefined' && 'highlights' in CSS
      ? (CSS as unknown as {
          highlights: { set: (name: string, highlight: unknown) => void; delete: (name: string) => void }
        }).highlights
      : null
    if (!registry) return
    registry.delete('maieutor-speech')
    if (!speechSpeaking || !speechSentence) return
    if (typeof Highlight === 'undefined') return
    const root = articleRef.current
    if (!root) return
    const range = speechHighlightRange(root, speechSentence)
    if (!range) return
    registry.set('maieutor-speech', new Highlight(range))
    if (Date.now() - lastManualScrollRef.current > 2000) {
      range.startContainer.parentElement?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
    }
    return () => {
      registry.delete('maieutor-speech')
    }
  }, [speechSentence, speechSpeaking])
  const readVisibleText = () => {
    if (speechSpeaking) {
      stopSpeech()
      return
    }
    // 只读正文，别把页头（文档类型/日期/字数预估/索引状态）念进去。
    const body = articleRef.current?.querySelector<HTMLElement>('[data-material-prose-body="true"]')
    const text = (body?.innerText ?? articleRef.current?.innerText ?? '').trim()
    if (!text) {
      toast.info(tr('当前没有可朗读的文本'))
      return
    }
    speakText(text.slice(0, 8000))
  }
  const projectById = useMemo(() => new Map(projects.map(p => [p.id, p])), [projects])
  const myProjects = (material.project_ids ?? []).map(id => projectById.get(id)).filter((p): p is ChatProject => Boolean(p))

  const clearSearchEffect = useCallback(() => {
    const active = searchEffectRef.current
    if (!active) return
    window.clearTimeout(active.timer)
    active.cleanup()
    searchEffectRef.current = null
  }, [])

  const applySearchHighlight = useCallback((hit: MaterialSearchHit, query: string) => {
    const root = articleRef.current
    if (!root) return
    clearSearchEffect()
    const cleanup = highlightSearchHit(root, hit.offset, query)
    if (!cleanup) return
    const timer = window.setTimeout(() => {
      cleanup()
      if (searchEffectRef.current?.cleanup === cleanup) searchEffectRef.current = null
    }, 2000)
    searchEffectRef.current = { cleanup, timer }
  }, [clearSearchEffect])

  const handleSearchJump = useCallback((hit: MaterialSearchHit, query: string) => {
    const target = Number.isSafeInteger(hit.offset) && hit.offset >= 0 ? hit.offset : 0
    if (content.length > limit && target >= limit - 180) {
      setLimit(Math.min(content.length, target + RENDER_CHUNK))
      setPendingSearch({ hit, query, nonce: ++searchNonceRef.current })
      return
    }
    applySearchHighlight(hit, query)
  }, [applySearchHighlight, content.length, limit])

  useEffect(() => () => clearSearchEffect(), [clearSearchEffect, material.id])

  useEffect(() => {
    setSearchOpen(false)
    setPendingSearch(null)
  }, [material.id])

  useEffect(() => {
    if (!pendingSearch) return
    const target = pendingSearch.hit.offset
    if (content.length > limit && target >= limit - 180) return
    const frame = requestAnimationFrame(() => {
      applySearchHighlight(pendingSearch.hit, pendingSearch.query)
      setPendingSearch(current => (current?.nonce === pendingSearch.nonce ? null : current))
    })
    return () => cancelAnimationFrame(frame)
  }, [pendingSearch, limit, content.length, applySearchHighlight])

  useEffect(() => {
    setLimit(RENDER_CHUNK)
    setPendingJump(null)
    setReadingChapterId(null)
    setQuizChapterId(null)
    setPdfChoice(null)
    setMarksOpen(false)
    setResume(null)
    setPendingOffset(null)
    setAnnotationDraft(null)
    setAnnotationBody('')
    lastProgressRef.current = null
    setEditing(Boolean(initialEditing && isEditableDoc))
    if (initialEditing && isEditableDoc) onConsumedInitialEdit?.()
    setDraftTitle(leafTitle)
    setDraftContent(raw)
    lastSyncedRawRef.current = raw
    lastSyncedTitleRef.current = leafTitle
    scrollRef.current?.scrollTo?.({ top: 0 })
    // Reset local reader/editor state only when switching materials.
  }, [material.id])

  useEffect(() => {
    let active = true
    setHighlights([])
    listHighlights(material.id)
      .then(response => {
        if (active) setHighlights(response.items ?? [])
      })
      .catch(() => {
        if (active) setHighlights([])
      })
    return () => {
      active = false
    }
  }, [material.id])

  useEffect(() => {
    let active = true
    setBookmarks([])
    setAnnotations([])
    setResume(null)
    lastProgressRef.current = null
    listBookmarks(material.id)
      .then(response => {
        if (active) setBookmarks(response.items ?? [])
      })
      .catch(() => {
        if (active) setBookmarks([])
      })
    listAnnotations(material.id)
      .then(response => {
        if (active) setAnnotations(response.items ?? [])
      })
      .catch(() => {
        if (active) setAnnotations([])
      })
    // Pictures have no text to measure, so they keep no reading position.
    if (kind !== 'image') {
      getReadingProgress(material.id)
        .then(progress => {
          if (!active || !progress) return
          const offset = Number(progress.offset) || 0
          if (progress.mode === 'pdf' && offset >= 1) {
            // PDF progress keeps the page number in offset; a text banner would jump nowhere.
            setPdfResumePage(offset)
            setPdfResumeKey(key => key + 1)
            setCurrentPdfPage(offset)
            // 上次是用原件模式读的：直接回到原件，别让用户再点一次切换。
            setPdfChoice({ materialId: material.id, mode: 'pdf' })
          } else if (offset > 0) {
            setResume({ ...progress, offset })
          }
        })
        .catch(() => {
          // No saved position yet (404) or offline — start at the top quietly.
        })
    }
    return () => {
      active = false
    }
  }, [material.id, kind])

  useEffect(() => {
    if (initialEditing && isEditableDoc) {
      setEditing(true)
      onConsumedInitialEdit?.()
    }
  }, [initialEditing, isEditableDoc, onConsumedInitialEdit])

  useEffect(() => {
    if (raw !== lastSyncedRawRef.current && draftContent === lastSyncedRawRef.current) {
      setDraftContent(raw)
      lastSyncedRawRef.current = raw
    }
  }, [raw, draftContent])

  useEffect(() => {
    if (leafTitle !== lastSyncedTitleRef.current && draftTitle === lastSyncedTitleRef.current) {
      setDraftTitle(leafTitle)
      lastSyncedTitleRef.current = leafTitle
    }
  }, [leafTitle, draftTitle])

  const uploadForEditor = useCallback(async (file: File) => {
    const r = await uploadImage(file)
    return r ? { url: r.url, alt: file.name } : null
  }, [])

  const saveDoc = useCallback(async (): Promise<boolean> => {
    if (!onSave || saving) return false
    const trimmed = draftTitle.trim()
    if (!trimmed) {
      toast.error('标题不能为空')
      return false
    }
    const nextLeaf =
      parsedPath.name.toLowerCase().endsWith('.md') && !trimmed.toLowerCase().endsWith('.md')
        ? `${trimmed}.md`
        : trimmed
    const fullTitle = buildMaterialTitle(parsedPath.folder, nextLeaf)
    const payload: { title?: string; content?: string } = {}
    if (fullTitle !== material.title) payload.title = fullTitle
    if (draftContent !== raw) payload.content = draftContent
    if (payload.title === undefined && payload.content === undefined) return true
    setSaving(true)
    try {
      const saved = await onSave(material, payload)
      lastSyncedRawRef.current = saved?.content ?? draftContent
      lastSyncedTitleRef.current = displayTitle(parseMaterialPath(saved?.title ?? fullTitle).name)
      toast.success('已保存')
      return true
    } catch (error) {
      toast.error(getApiErrorMessage(error, '保存失败，请稍后重试'))
      return false
    } finally {
      setSaving(false)
    }
  }, [draftContent, draftTitle, material, onSave, parsedPath.folder, parsedPath.name, raw, saving])

  const handleInlineTitleCommit = useCallback(
    async (next: string) => {
      if (!onSave) return
      const trimmed = next.trim()
      if (!trimmed) {
        toast.error('标题不能为空')
        return
      }
      const nextLeaf =
        parsedPath.name.toLowerCase().endsWith('.md') && !trimmed.toLowerCase().endsWith('.md')
          ? `${trimmed}.md`
          : trimmed
      const fullTitle = buildMaterialTitle(parsedPath.folder, nextLeaf)
      if (fullTitle === material.title) return
      try {
        const saved = await onSave(material, { title: fullTitle })
        const savedLeaf = displayTitle(parseMaterialPath(saved?.title ?? fullTitle).name)
        lastSyncedTitleRef.current = savedLeaf
        setDraftTitle(savedLeaf)
        toast.success('已保存')
      } catch (error) {
        toast.error(getApiErrorMessage(error, '保存失败，请稍后重试'))
      }
    },
    [material, onSave, parsedPath.folder, parsedPath.name],
  )

  useEffect(() => {
    if (!editing) return
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
        e.preventDefault()
        void saveDoc()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [editing, saveDoc])

  const switchEditMode = async (next: 'read' | 'write') => {
    if (next === 'write') {
      setDraftTitle(leafTitle)
      setDraftContent(raw)
      lastSyncedRawRef.current = raw
      lastSyncedTitleRef.current = leafTitle
      setEditing(true)
      return
    }
    if (dirty) {
      const ok = await saveDoc()
      if (!ok) return
    }
    setEditing(false)
  }

  const discardDraft = () => {
    setDraftTitle(leafTitle)
    setDraftContent(raw)
    lastSyncedRawRef.current = raw
    lastSyncedTitleRef.current = leafTitle
  }

  const handleOutlineJump = (entry: OutlineEntry) => {
    if (content.length > limit && entry.offset >= limit - 180) {
      setLimit(Math.min(content.length, entry.offset + RENDER_CHUNK))
      setPendingJump({ entry, nonce: ++jumpNonceRef.current })
      return
    }
    scrollToOutlineEntry(scrollRef.current, entry, content.length, 'smooth')
  }

  useEffect(() => {
    if (!pendingJump) return
    if (content.length > limit && pendingJump.entry.offset >= limit - 180) return
    const target = pendingJump.entry
    const frame = requestAnimationFrame(() => {
      scrollToOutlineEntry(scrollRef.current, target, content.length, 'smooth')
      setPendingJump(current => (current?.nonce === pendingJump.nonce ? null : current))
    })
    return () => cancelAnimationFrame(frame)
  }, [pendingJump, limit, content.length])

  /** Jump to a character offset, revealing the chunk first when it is not rendered yet. */
  const jumpToOffset = useCallback((offset: number) => {
    const target = Number.isFinite(offset) && offset > 0 ? offset : 0
    if (content.length > limit && target >= limit - 180) {
      setLimit(Math.min(content.length, target + RENDER_CHUNK))
      setPendingOffset({ offset: target, nonce: ++offsetNonceRef.current })
      return
    }
    const el = scrollRef.current
    if (!scrollContainerToCharOffset(el, target)) {
      scrollReaderToOffset(el, target, content.length)
    }
  }, [content.length, limit])

  useEffect(() => {
    if (!pendingOffset) return
    if (content.length > limit && pendingOffset.offset >= limit - 180) return
    const target = pendingOffset.offset
    const frame = requestAnimationFrame(() => {
      const el = scrollRef.current
      if (!scrollContainerToCharOffset(el, target)) {
        scrollReaderToOffset(el, target, content.length)
      }
      setPendingOffset(current => (current?.nonce === pendingOffset.nonce ? null : current))
    })
    return () => cancelAnimationFrame(frame)
  }, [pendingOffset, limit, content.length])

  // Keep a light record of where the reader stopped: write after 1.5s of quiet
  // scrolling (and once more on leave), skipping writes that barely moved.
  useEffect(() => {
    // EPUB 有自己的进度通道（spine 序号 + mode=epub），这里再写 text 进度会把
    // 服务端记录覆盖成 offset 0：新设备首次打开就把续读位置清零了。
    if (kind === 'image' || kind === 'epub' || editing) return
    const el = scrollRef.current
    if (!el) return
    const flush = () => {
      const next = measureReadingPosition(el, content.length, outline)
      const previous = lastProgressRef.current
      lastProgressRef.current = { offset: next.offset, percent: next.percent }
      if (previous && Math.abs(previous.offset - next.offset) < 32) return
      const anchor = buildReadingAnchor(content, next.offset)
      void saveReadingProgress(material.id, {
        ...next,
        ...(anchor ?? {}),
        mode: 'text',
        device_id: deviceId(),
      }).catch(() => {
        // Losing a progress ping is harmless; the next scroll retries.
      })
    }
    const onScroll = () => {
      window.clearTimeout(progressTimerRef.current)
      progressTimerRef.current = window.setTimeout(flush, PROGRESS_SAVE_DELAY)
    }
    el.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      el.removeEventListener('scroll', onScroll)
      window.clearTimeout(progressTimerRef.current)
      flush()
    }
  }, [material.id, content.length, outline, kind, editing])

  /** PDF reading position: the page lives in offset, percent feeds the shelf. */
  const handlePdfPageChange = useCallback(
    (pageNumber: number, total: number) => {
      setCurrentPdfPage(pageNumber)
      setPdfTotal(total || 0)
      if (!total || pageNumber < 1) return
      window.clearTimeout(pdfProgressTimerRef.current)
      pdfProgressTimerRef.current = window.setTimeout(() => {
        void saveReadingProgress(material.id, {
          offset: pageNumber,
          percent: Math.min(100, (pageNumber / total) * 100),
          mode: 'pdf',
          device_id: deviceId(),
        }).catch(() => {
          // A lost page ping is harmless; turning to another page retries.
        })
      }, PROGRESS_SAVE_DELAY)
    },
    [material.id],
  )

  useEffect(() => () => window.clearTimeout(pdfProgressTimerRef.current), [])

  // URL-bound chapter navigation is stable across reloads, not only on clicks
  // within the outline. Large sources reveal the relevant text chunk first.
  useEffect(() => {
    if (!validLinkedChapter || !chapters.data || !content) return
    const chapter = chapters.data.find(item => item.id === linkedChapterId)
    if (!chapter) return
    const expected = normalizeMatchText(chapter.title)
    const entry = outline.find(item => {
      const heading = normalizeMatchText(item.text)
      return expected.length >= 3 && (heading.includes(expected) || expected.includes(heading))
    })
    const sourcePosition = entry ? entry.offset : content.toLocaleLowerCase().indexOf(chapter.title.toLocaleLowerCase())
    if (sourcePosition >= limit - 180 && sourcePosition >= 0 && content.length > limit) {
      setLimit(Math.min(content.length, sourcePosition + RENDER_CHUNK))
      return
    }
    const frame = requestAnimationFrame(() => {
      const root = scrollRef.current
      if (!root) return
      if (entry) {
        scrollToOutlineEntry(root, entry, content.length, 'auto')
      } else if (sourcePosition >= 0 && content.length > 0) {
        // Plain text / extracted PDF cannot expose semantic heading DOM IDs.
        root.scrollTop = (sourcePosition / content.length) * root.scrollHeight
      }
    })
    return () => cancelAnimationFrame(frame)
  }, [linkedChapterId, validLinkedChapter, chapters.data, content, outline, limit])

  const ask = (question: string, openReader = false) => {
    const query = new URLSearchParams({ ask: question, context: title, material_id: String(material.id) })
    if (openReader) query.set('reader', '1')
    navigate(`/?${query.toString()}`)
  }

  const activeDocRole: MaterialDocRole =
    docRoleChoice?.materialId === material.id
      ? docRoleChoice.role
      : normalizeDocRole(detail.data?.doc_role ?? material.doc_role)

  const handleChangeDocRole = async (nextRole: MaterialDocRole) => {
    if (updatingRole || nextRole === activeDocRole) return
    const previous = activeDocRole
    setDocRoleChoice({ materialId: material.id, role: nextRole })
    setUpdatingRole(true)
    try {
      await updateMaterialDocRole(material.id, nextRole)
      void queryClient.invalidateQueries({ queryKey: qk.materials })
      void queryClient.invalidateQueries({ queryKey: ['materials', 'detail', material.id] })
      void queryClient.invalidateQueries({ queryKey: ['materials', 'folder-mindmap'] })
      toast.success(trf('已将资料类型设为「{0}」', [docRoleLabel(nextRole)]))
    } catch (error) {
      setDocRoleChoice({ materialId: material.id, role: previous })
      toast.error(getApiErrorMessage(error, tr('更新资料类型失败，请稍后重试')))
    } finally {
      setUpdatingRole(false)
    }
  }

  const handleAskCurrentPdfPage = async ({ blob, page }: { blob: Blob; page: number; totalPages: number }) => {
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result || ''))
        reader.onerror = () => reject(new Error(tr('读取当前页截图失败')))
        reader.readAsDataURL(blob)
      })
      stagePendingCoachImages([dataUrl], useAuthStore.getState().user?.id)
      const query = new URLSearchParams({
        ask: `帮我精讲《${title}》第 ${page} 页的核心内容`,
        context: title,
        material_id: String(material.id),
        reader: '1',
        capture_img: '1',
      })
      navigate(`/?${query.toString()}`)
    } catch (error) {
      toast.error(getApiErrorMessage(error, tr('当前页截图准备失败，请稍后重试')))
    }
  }

  const { target: selectionTarget, dismiss: dismissSelection } = useMaterialTextSelection(
    articleRef,
    scrollRef,
    kind !== 'image',
  )

  const handleSelectionSideAsk = async (term: string, excerpt: string) => {
    try {
      const created = await createSideThread({
        term: term.slice(0, 80),
        source_excerpt: excerpt.slice(0, 1200),
        material_id: material.id,
      })
      useCompanion.getState().openSideThread(created.id)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '打开临时追问失败，请稍后重试'))
    }
  }

  const handleSelectionAddNote = async (excerpt: string) => {
    const snippetTitle = excerpt.length <= 28 ? excerpt : `${excerpt.slice(0, 28)}…`
    const sourceChapterId = readingChapterId ?? (validLinkedChapter ? linkedChapterId : null)
    const sourceRef = {
      v: 1,
      material_id: material.id,
      ...(sourceChapterId ? { chapter_id: sourceChapterId } : {}),
      ...(kind === 'pdf' && currentPdfPage > 0 ? { page: currentPdfPage } : {}),
      quote: excerpt.slice(0, 500),
      timestamp: new Date().toISOString(),
    }
    try {
      await createNote({
        title: `${title} · ${snippetTitle}`.slice(0, 120),
        content: `> ${excerpt}\n\n来源：《${title}》`,
        note_type: 'reading',
        material_id: material.id,
        chapter_id: sourceChapterId,
        source_ref: sourceRef,
      })
      toast.success('已摘录到笔记', {
        actions: [{ label: '查看笔记', onClick: () => navigate('/notes') }],
      })
    } catch (error) {
      toast.error(getApiErrorMessage(error, '保存到笔记失败，请稍后重试'))
    }
  }

  /** PDF 画布选中矩形（归一化到本页渲染尺寸）；取不到返回 null。 */
  const pdfSelectionRects = (): [number, number, number, number][] | null => {
    const layer = document.querySelector('[data-pdf-text-layer="true"]') as HTMLElement | null
    const sel = typeof window === 'undefined' ? null : window.getSelection()
    if (!layer || !sel || sel.isCollapsed || sel.rangeCount === 0) return null
    const anchor = sel.anchorNode
    if (!anchor || !layer.contains(anchor)) return null
    const box = layer.getBoundingClientRect()
    const rects = normalizeRects(sel.getRangeAt(0).getClientRects(), box.width, box.height, {
      left: box.left,
      top: box.top,
    })
    return rects.length > 0 ? rects.map(r => [r[0], r[1], r[2], r[3]]) : null
  }

  const handleSelectionHighlight = async (excerpt: string) => {
    const quote = excerpt.slice(0, 2000)

    // PDF 画布：字符偏移没有意义，改存页码 + 归一化矩形
    if (kind === 'pdf' && pdfViewMode === 'pdf') {
      const rects = pdfSelectionRects()
      if (!rects) {
        toast.error('没取到这一页的文字位置，请重新选中后再试')
        return
      }
      try {
        const created = await createHighlight(material.id, {
          quote,
          start_offset: -1,
          end_offset: -1,
          color: 'amber',
          locator: encodeLocator({ v: 1, k: 'pdf', p: currentPdfPage, r: rects }),
        })
        setHighlights(current => (
          current.some(item => item.id === created.id) ? current : [...current, created]
        ))
        toast.success('已高亮')
      } catch (error) {
        toast.error(getApiErrorMessage(error, '高亮保存失败，请稍后重试'))
      }
      return
    }

    const rawIndex = raw.indexOf(quote)
    const contentIndex = rawIndex >= 0 ? rawIndex : content.indexOf(quote)
    try {
      const created = await createHighlight(material.id, {
        quote,
        start_offset: contentIndex >= 0 ? contentIndex : -1,
        end_offset: contentIndex >= 0 ? contentIndex + quote.length : -1,
        color: 'amber',
      })
      setHighlights(current => (
        current.some(item => item.id === created.id) ? current : [...current, created]
      ))
      toast.success('已高亮')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '高亮保存失败，请稍后重试'))
    }
  }

  const handleRemoveHighlight = async (highlightId: number) => {
    setHighlights(current => current.filter(item => item.id !== highlightId))
    try {
      await deleteHighlight(highlightId)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '取消高亮失败，请稍后重试'))
      try {
        const response = await listHighlights(material.id)
        setHighlights(response.items ?? [])
      } catch {
        // Keep the optimistic removal; the next open will reload from the server.
      }
    }
  }

  const handleAddBookmark = async () => {
    try {
      // EPUB：spine 序号 + 章节内比例 + 章节 CFI；PDF 画布：页码。
      // 其他类型沿用字符偏移（locator 为 null），老逻辑不变。
      if (kind === 'epub') {
        const here = epubLocationRef.current
        const created = await createBookmark(material.id, {
          offset: here.spine,
          percent: Math.round((((here.spine + here.fraction) / Math.max(epubTotal, 1)) * 1000)) / 10,
          label: `第 ${here.spine + 1} 节`,
          chapter_title: null,
          quote: epubSelection?.text ?? '这一节的阅读位置',
          locator: encodeLocator({
            v: 1,
            k: 'epub',
            s: here.spine,
            f: Math.round(here.fraction * 1000) / 1000,
            ...(here.cfi ? { c: here.cfi } : {}),
          }),
        })
        setBookmarks(current => (
          current.some(item => item.id === created.id) ? current : [created, ...current]
        ))
        toast.success('已加书签')
        return
      }

      if (kind === 'pdf' && pdfViewMode === 'pdf') {
        const total = Math.max(pdfTotal, 1)
        const created = await createBookmark(material.id, {
          offset: currentPdfPage,
          percent: Math.round((currentPdfPage / total) * 1000) / 10,
          label: `第 ${currentPdfPage} 页`,
          chapter_title: null,
          locator: encodeLocator({ v: 1, k: 'pdf', p: currentPdfPage }),
        })
        setBookmarks(current => (
          current.some(item => item.id === created.id) ? current : [created, ...current]
        ))
        toast.success('已加书签')
        return
      }

      const position = measureReadingPosition(scrollRef.current, content.length, outline)
      const anchor = buildReadingAnchor(content, position.offset)
      const created = await createBookmark(material.id, {
        offset: position.offset,
        percent: position.percent,
        label: position.chapter_title,
        chapter_title: position.chapter_title,
        ...(anchor ?? {}),
      })
      setBookmarks(current => (
        current.some(item => item.id === created.id) ? current : [created, ...current]
      ))
      toast.success('已加书签')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '加书签失败，请稍后重试'))
    }
  }

  const handleRemoveBookmark = async (bookmarkId: number) => {
    setBookmarks(current => current.filter(item => item.id !== bookmarkId))
    try {
      await deleteBookmark(bookmarkId)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '删除书签失败，请稍后重试'))
      try {
        const response = await listBookmarks(material.id)
        setBookmarks(response.items ?? [])
      } catch {
        // Keep the optimistic removal.
      }
    }
  }

  const handleRemoveAnnotation = async (annotationId: number) => {
    setAnnotations(current => current.filter(item => item.id !== annotationId))
    try {
      await deleteAnnotation(annotationId)
    } catch (error) {
      toast.error(getApiErrorMessage(error, '删除批注失败，请稍后重试'))
      try {
        const response = await listAnnotations(material.id)
        setAnnotations(response.items ?? [])
      } catch {
        // Keep the optimistic removal.
      }
    }
  }

  const handleUpdateAnnotation = async (annotationId: number, body: string) => {
    const trimmed = body.trim()
    if (!trimmed) return
    const previous = annotations
    setAnnotations(current => current.map(item => (
      item.id === annotationId ? { ...item, body: trimmed } : item
    )))
    try {
      const updated = await updateAnnotation(annotationId, { body: trimmed })
      setAnnotations(current => current.map(item => (item.id === updated.id ? updated : item)))
      toast.success('批注已保存')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '批注保存失败，请稍后重试'))
      setAnnotations(previous)
    }
  }

  const startAnnotation = (target: SelectionTarget) => {
    const viewport = typeof window === 'undefined' ? 412 : window.innerWidth
    const width = Math.min(352, Math.max(220, viewport - 24))
    const half = width / 2
    const left = Math.min(Math.max(target.left, half + 8), Math.max(half + 8, viewport - half - 8))
    setAnnotationBody('')
    setAnnotationDraft({ quote: target.text, top: target.top, left, placement: target.placement })
  }

  const saveAnnotation = async () => {
    const draft = annotationDraft
    const body = annotationBody.trim()
    if (!draft || !body || annotationSaving) return
    const quote = draft.quote.slice(0, 2000)
    const rawIndex = raw.indexOf(quote)
    const contentIndex = rawIndex >= 0 ? rawIndex : content.indexOf(quote)
    setAnnotationSaving(true)
    try {
      // EPUB / PDF 画布：定位靠 locator，字符偏移留 -1 不参与跳转
      if (draft.locator) {
        const created = await createAnnotation(material.id, {
          quote,
          start_offset: -1,
          end_offset: -1,
          body,
          color: 'amber',
          chapter_title: null,
          locator: draft.locator,
        })
        setAnnotations(current => (
          current.some(item => item.id === created.id) ? current : [created, ...current]
        ))
        toast.success('已记下批注')
        setAnnotationDraft(null)
        setAnnotationBody('')
        return
      }
      const startIndex = contentIndex >= 0 ? contentIndex : -1
      const anchor = startIndex >= 0 ? buildReadingAnchor(content, startIndex) : null
      const chapterTitle = startIndex >= 0
        ? measureReadingPosition(scrollRef.current, content.length, outline).chapter_title
        : null
      const created = await createAnnotation(material.id, {
        quote,
        start_offset: startIndex,
        end_offset: contentIndex >= 0 ? contentIndex + quote.length : -1,
        body,
        color: 'amber',
        chapter_title: chapterTitle,
        ...(anchor
          ? {
              quote_prefix: anchor.quote_prefix,
              quote_suffix: anchor.quote_suffix,
              content_hash: anchor.content_hash,
            }
          : {}),
      })
      setAnnotations(current => (
        current.some(item => item.id === created.id) ? current : [created, ...current]
      ))
      toast.success('已记下批注')
      setAnnotationDraft(null)
      setAnnotationBody('')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '批注保存失败，请稍后重试'))
    } finally {
      setAnnotationSaving(false)
    }
  }

  /** EPUB 高亮/批注 → iframe 内的绘制清单（跨章节，按 spine 分发）。 */
  const epubMarkList = useMemo<EpubMarkPaint[]>(() => {
    const out: EpubMarkPaint[] = []
    for (const item of highlights) {
      const loc = parseLocator(item.locator)
      if (loc?.k !== 'epub') continue
      out.push({
        id: item.id,
        spine: loc.s,
        cfi: loc.c ?? null,
        color: item.color || 'amber',
        quote: item.quote,
      })
    }
    for (const item of annotations) {
      const loc = parseLocator(item.locator)
      if (loc?.k !== 'epub') continue
      out.push({
        id: 100000 + item.id,
        spine: loc.s,
        cfi: loc.c ?? null,
        color: item.color || 'amber',
        quote: item.quote,
      })
    }
    return out
  }, [highlights, annotations])

  /** PDF 画布高亮/批注 → 按页分发的矩形清单。 */
  const pdfMarkList = useMemo<PdfPageMark[]>(() => {
    const out: PdfPageMark[] = []
    for (const item of highlights) {
      const loc = parseLocator(item.locator)
      if (loc?.k !== 'pdf' || !loc.r?.length) continue
      out.push({ id: item.id, page: loc.p, rects: loc.r, color: item.color || 'amber' })
    }
    for (const item of annotations) {
      const loc = parseLocator(item.locator)
      if (loc?.k !== 'pdf' || !loc.r?.length) continue
      out.push({ id: 100000 + item.id, page: loc.p, rects: loc.r, color: item.color || 'amber' })
    }
    return out
  }, [highlights, annotations])

  /** 标记面板跳转：按 locator 分派到 EPUB / PDF 画布 / 文字偏移。 */
  const insightsLoadedRef = useRef(false)
  useEffect(() => {
    if (!marksOpen || insightsLoadedRef.current) return
    insightsLoadedRef.current = true
    let cancelled = false
    void listInsights(material.id)
      .then(res => { if (!cancelled) setInsights(res.items) })
      .catch(() => { insightsLoadedRef.current = false })
    return () => { cancelled = true }
  }, [marksOpen, material.id])

  const jumpToPdfPage = (pageNo: number) => {
    if (!Number.isFinite(pageNo) || pageNo < 1) return
    setMarksOpen(false)
    setPdfViewMode('pdf')
    setPdfResumePage(pageNo)
    setPdfResumeKey(key => key + 1)
  }

  const handleRemoveInsight = async (insightId: number) => {
    const previous = insights
    setInsights(list => list.filter(item => item.id !== insightId))
    try {
      await deleteInsight(insightId)
    } catch {
      setInsights(previous)
    }
  }

  const handleMarkJump = (target: { offset: number; locator?: string | null }) => {
    const loc = parseLocator(target.locator)
    if (loc?.k === 'epub') {
      setEpubJump({ spine: loc.s, fraction: loc.f ?? 0, cfi: loc.c ?? null })
    } else if (loc?.k === 'pdf') {
      setPdfResumePage(loc.p)
      setPdfResumeKey(key => key + 1)
    } else {
      jumpToOffset(target.offset)
    }
    setMarksOpen(false)
  }

  /** EPUB iframe 选中的文字：单独一条操作条，因为 popover 挂在正文容器上，够不到 iframe。 */
  const handleEpubHighlight = async () => {
    const sel = epubSelection
    if (!sel) return
    try {
      const created = await createHighlight(material.id, {
        quote: sel.text,
        start_offset: -1,
        end_offset: -1,
        color: 'amber',
        locator: encodeLocator({
          v: 1,
          k: 'epub',
          s: sel.spine,
          ...(sel.cfi ? { c: sel.cfi } : {}),
        }),
      })
      setHighlights(current => (
        current.some(item => item.id === created.id) ? current : [...current, created]
      ))
      setEpubSelection(null)
      toast.success('已高亮')
    } catch (error) {
      toast.error(getApiErrorMessage(error, '高亮保存失败，请稍后重试'))
    }
  }

  const handleEpubAnnotate = () => {
    const sel = epubSelection
    if (!sel) return
    setAnnotationBody('')
    setAnnotationDraft({
      quote: sel.text,
      top: Math.max(80, window.innerHeight * 0.28),
      left: Math.max(16, window.innerWidth / 2 - 170),
      placement: 'bottom',
      locator: encodeLocator({
        v: 1,
        k: 'epub',
        s: sel.spine,
        ...(sel.cfi ? { c: sel.cfi } : {}),
      }),
    })
    setEpubSelection(null)
  }

  const selectionActions: SelectionPopoverAction[] = [
    {
      key: 'highlight',
      label: tr('高亮'),
      tone: 'evidence',
      icon: <Highlighter aria-hidden="true" />,
      onSelect: target => void handleSelectionHighlight(target.text),
    },
    {
      key: 'annotate',
      label: tr('批注'),
      tone: 'evidence',
      icon: <StickyNote aria-hidden="true" />,
      onSelect: target => startAnnotation(target),
    },
    {
      key: 'askCoach',
      label: tr('问教练'),
      tone: 'ink',
      icon: <MessageSquareText aria-hidden="true" />,
      onSelect: target => ask(`请结合原资料帮我解释这段内容：\n\n> ${target.text}`, true),
    },
    {
      key: 'sideAsk',
      label: tr('问教练球'),
      tone: 'live',
      icon: <MessageCircleQuestion aria-hidden="true" />,
      onSelect: target => void handleSelectionSideAsk(target.term, target.text),
    },
    ...(onSearchContent
      ? [{
          key: 'search',
          label: tr('搜资料'),
          tone: 'ink' as const,
          icon: <Search aria-hidden="true" />,
          onSelect: (target: SelectionTarget) => onSearchContent(target.text.slice(0, 80)),
        }]
      : []),
    {
      key: 'note',
      label: tr('添加到笔记'),
      tone: 'evidence',
      icon: <NotebookPen aria-hidden="true" />,
      onSelect: target => void handleSelectionAddNote(target.text),
    },
  ]

  const discussPlan = () => {
    const en = getLocale() === 'en-US'
    const ask = en
      ? 'I want to study ' + title + '. Help me work out a study plan.'
      : '我想学《' + title + '》，帮我一起定一个学习方案。'
    navigate('/coach?' + new URLSearchParams({ ask, context: title, material_id: String(material.id) }))
  }

  const learn = async () => {
    if (alreadyPlanned) {
      navigate(nextStudyRoute || '/today')
      return
    }
    if (savedProposalId) {
      setProposalId(savedProposalId)
      return
    }
    setLearning(true)
    try {
      const r = await onStartLearning(material)
      setStudyResult(r)
      if (r.status === 'already_planned') {
        setAlreadyPlanned(true)
        toast.info('这份资料已经安排过学习任务', {
          description: '直接回到下一课，继续完成尚未学完的任务。',
          actions: [{ label: '继续学习', onClick: () => navigate(nextStudyRoute || '/today') }],
        })
      } else if (r.status === 'no_text') {
        toast.warning('这份资料里没有能识别的文字', {
          description: '可能是扫描版 PDF。请尝试上传带有文字的文件。',
        })
      } else if (r.status === 'no_chapters') {
        toast.warning('没能识别出这份资料的章节', {
          description: '可以重试，或者手动添加章节后再开始学习。',
          actions: [{ label: '重试', onClick: () => void learn() }],
        })
      } else if (r.proposal?.id) {
        setSavedProposalId(r.proposal.id)
        setProposalId(r.proposal.id)
      } else {
        toast.warning('学习方案暂时不可用，请重新分析资料。')
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error, '没能开始学习，请稍后重试'))
    } finally {
      setLearning(false)
    }
  }

  const hasInlineProjects = myProjects.length > 0 || projects.length > 0
  const menu = [
    ...(!hasInlineProjects
      ? [{ key: 'projects', label: '归入项目…', icon: <FolderKanban />, onSelect: () => setProjectsOpen(true) }]
      : []),
    { key: 'note', label: '写一篇读书笔记', icon: <NotebookPen />, onSelect: () => navigate('/notes?new=1') },
    ...(ready.canRetry
      ? [
          {
            key: 'retry',
            label: '重建检索索引',
            icon: <RefreshCw />,
            disabled: retrying,
            onSelect: async () => {
              setRetrying(true)
              try {
                await onRetryIndex(material)
              } finally {
                setRetrying(false)
              }
            },
          },
        ]
      : []),
    { key: 'sep', type: 'separator' as const },
    { key: 'delete', label: '删除资料', icon: <Trash2 />, tone: 'danger' as const, onSelect: () => setRemoving(true) },
  ]

  return (
    <section className={s.reader} aria-label={`阅读：${title}`}>
      <div className={s.readerBar}>
        <span className="mx-show-compact">
          <IconButton label="返回资料列表" onClick={onBack}>
            <ArrowLeft />
          </IconButton>
        </span>
        <span className={s.spacer} />
        {isEditableDoc && (
          <Segmented
            size="sm"
            ariaLabel="阅读或编辑"
            value={editing ? 'write' : 'read'}
            onChange={v => void switchEditMode(v)}
            options={[
              { value: 'read', label: '阅读', icon: <Eye /> },
              { value: 'write', label: '编辑', icon: <Pencil /> },
            ]}
          />
        )}
        {isEditableDoc && editing && (
          dirty || saving ? (
            <>
              {dirty && !saving && (
                <IconButton label="放弃未保存的修改" size="sm" onClick={discardDraft}>
                  <Undo2 />
                </IconButton>
              )}
              <Button size="sm" variant="primary" icon={<Save />} loading={saving} onClick={() => void saveDoc()}>
                保存
              </Button>
            </>
          ) : (
            <span className={s.savedPill}>已保存</span>
          )
        )}
        {hasOriginalPreview && (
          <Segmented
            size="sm"
            ariaLabel={kind === 'pdf' ? 'PDF 阅读模式' : '文档阅读模式'}
            value={pdfViewMode}
            onChange={setPdfViewMode}
            options={[
              { value: 'pdf', label: kind === 'pdf' ? '原件 PDF' : '原版排版' },
              { value: 'text', label: '提取文本' },
            ]}
          />
        )}
        {!editing && showExtractionReport && (
          <Button
            size="sm"
            variant="secondary"
            icon={<Stethoscope />}
            data-testid="open-extraction-report"
            onClick={() => setReportOpen(true)}
          >
            解析质检
          </Button>
        )}
        {!editing && showExtractionReport && (
          <Button
            size="sm"
            variant="secondary"
            icon={<Sparkles />}
            data-testid="open-poster"
            onClick={() => setPosterOpen(true)}
          >
            知识海报
          </Button>
        )}
        {!editing && speechSupported && kind !== 'image' && !(hasOriginalPreview && pdfViewMode === 'pdf') && (
          <Button
            size="sm"
            variant="secondary"
            icon={speechSpeaking ? <Square /> : <Volume2 />}
            aria-pressed={speechSpeaking}
            onClick={readVisibleText}
          >
            {tr(speechSpeaking ? '停止' : '朗读')}
          </Button>
        )}
        {!editing && translationEligible && (
          <Button
            size="sm"
            variant="secondary"
            icon={<Languages />}
            aria-pressed={translationOpen}
            data-testid="open-translation"
            onClick={() => setTranslationOpen(open => !open)}
          >
            {tr(translationOpen ? '收起翻译' : '翻译')}
          </Button>
        )}
        {!editing && outline.length >= 2 && (
          <span className={s.tocToggle}>
            <IconButton label="目录" onClick={() => setTocOpen(true)}>
              <ListTree />
            </IconButton>
          </span>
        )}
        {!editing && (
          <>
            <IconButton
              label="书签"
              data-testid="reader-add-bookmark"
              onClick={() => void handleAddBookmark()}
            >
              <Bookmark />
            </IconButton>
            <IconButton
              label="标记"
              aria-expanded={marksOpen}
              data-testid="reader-open-marks"
              onClick={() => setMarksOpen(true)}
            >
              <StickyNote />
            </IconButton>
          </>
        )}
        {!editing && (
          <IconButton
            label="搜正文"
            aria-expanded={searchOpen}
            aria-controls="material-search-panel"
            onClick={() => setSearchOpen(open => !open)}
          >
            <Search />
          </IconButton>
        )}
        <Menu
          items={menu}
          trigger={
            <IconButton label="资料操作">
              <MoreHorizontal />
            </IconButton>
          }
        />
      </div>

      {!editing && speechSpeaking && (
        <div className={s.speechBar} role="status" aria-live="polite" data-testid="speech-bar">
          <span className={s.speechText}>
            {speechSentence
              ? trf('正在朗读：{0}', [speechSentence])
              : tr('准备朗读本页…')}
          </span>
          <button type="button" className={s.speechStop} onClick={stopSpeech}>
            {tr('停止')}
          </button>
        </div>
      )}

      {translationOpen && !editing && (
        <MaterialTranslationPanel materialId={material.id} source={raw} onClose={() => setTranslationOpen(false)} />
      )}

      {searchOpen && !editing && (
        <MaterialSearchPanel
          materialId={material.id}
          onClose={() => setSearchOpen(false)}
          onJump={handleSearchJump}
        />
      )}

      <div className={s.readerScroll} ref={scrollRef}>
        {validLinkedTask && <StudyBar key={linkedTaskId} taskId={linkedTaskId}
          materialId={material.id} chapterId={validLinkedChapter ? linkedChapterId : null} />}

        {resume && !editing && (
          <div className={s.resumeBar} role="status">
            <span className={s.resumeText}>
              上次读到 {Math.round(resume.percent)}%
              {resume.chapter_title ? ` · ${resume.chapter_title}` : ''}
              {resumeDrifted && (
                <span className={s.resumeDrift} data-testid="resume-drift">
                  正文已更新 · 按原文定位
                </span>
              )}
            </span>
            <div className={s.resumeActions}>
              <button
                type="button"
                className={s.resumePrimary}
                data-testid="resume-continue"
                onClick={() => {
                  // 正文换过版本时旧偏移会飘，优先按保存的原文片段重新定位。
                  const target = relocateOffset(content, resume) ?? resume.offset
                  jumpToOffset(target)
                  setResume(null)
                }}
              >
                继续
              </button>
              <button
                type="button"
                className={s.resumeGhost}
                data-testid="resume-restart"
                onClick={() => {
                  scrollReaderToOffset(scrollRef.current, 0, content.length, 'auto')
                  setResume(null)
                }}
              >
                从头读
              </button>
            </div>
          </div>
        )}

        <div
          className={s.readerBody}
          data-material-kind={kind}
          data-no-outline={(editing || outline.length < 2) || undefined}
          data-wide-original={(hasOriginalPreview && pdfViewMode === 'pdf') || undefined}
        >
          <article ref={articleRef}>
            <header className={s.head} key={`head-${material.id}`}>
              <div className={s.kicker}>
                <span>
                  <FileText aria-hidden />
                  {KIND_META[kind].label}
                </span>
                <Menu
                  align="start"
                  trigger={
                    <button
                      type="button"
                      className={s.docRoleTrigger}
                      data-role={activeDocRole}
                      disabled={updatingRole}
                      aria-label={trf('资料类型：{0}，点击切换', [docRoleLabel(activeDocRole)])}
                    >
                      <span>{docRoleLabel(activeDocRole)}</span>
                      <ChevronDown size={11} aria-hidden />
                    </button>
                  }
                  items={DOC_ROLE_OPTIONS.map(opt => ({
                    key: opt.value,
                    label: tr(opt.label),
                    icon: activeDocRole === opt.value ? <Check /> : undefined,
                    onSelect: () => void handleChangeDocRole(opt.value),
                  }))}
                />
                {isEditableDoc && !editing && parsedPath.folder && (
                  <span className={s.kickerFolder}>{parsedPath.folder}</span>
                )}
                <span>{shortDate(material.created_at)} 加入</span>
                {content && (
                  <span>
                    约 {formatCount(textLength(content))} 字 · 读完约 {readingMinutes(content)} 分钟
                  </span>
                )}
                {!showReadinessStrip && (
                  <Tooltip label={ready.detail ? `${ready.label} · ${ready.detail}` : ready.label}>
                    <span
                      className={s.kickerStatus}
                      data-tone={ready.tone}
                      tabIndex={0}
                      aria-label={`${ready.label}${ready.detail ? ` · ${ready.detail}` : ''}`}
                    >
                      <i className={s.kickerStatusDot} aria-hidden />
                      <span className="mx-visually-hidden">{ready.label}</span>
                    </span>
                  </Tooltip>
                )}
              </div>
              {editing ? (
                <input
                  className={s.editorTitleInput}
                  value={draftTitle}
                  onChange={e => setDraftTitle(e.target.value)}
                  placeholder="文档标题"
                  aria-label="文档标题"
                />
              ) : isEditableDoc ? (
                <div role="heading" aria-level={1} className={s.titleEditable} title={title}>
                  <InlineEditableTitle
                    value={leafTitle}
                    ariaLabel="文档标题"
                    placeholder="文档标题"
                    className={s.titleEditableControl}
                    onCommit={handleInlineTitleCommit}
                  />
                </div>
              ) : (
                <h1 className={s.title} title={title}>{title}</h1>
              )}

              {showReadinessStrip && (
                <div ref={readinessStripRef} className={s.readinessStrip}>
                  <ActionStrip
                    tone={ready.tone === 'danger' ? 'danger' : ready.key === 'indexing' ? 'evidence' : 'live'}
                    icon={<StatusIcon tone={ready.tone} />}
                    title={ready.label}
                    detail={ready.detail}
                    progress={
                      ready.key === 'indexing'
                        ? { percent: ready.progress?.percent ?? null, label: '语义索引进度' }
                        : undefined
                    }
                    action={
                      ready.canRetry ? (
                        <Button
                          size="sm"
                          variant="secondary"
                          icon={<RefreshCw />}
                          loading={retrying}
                          onClick={async () => {
                            setRetrying(true)
                            try {
                              await onRetryIndex(material)
                            } finally {
                              setRetrying(false)
                            }
                          }}
                        >
                          重试
                        </Button>
                      ) : undefined
                    }
                  />
                </div>
              )}

              {!editing && readingChapterId != null && (
                <div style={{ marginBottom: 8 }}>
                  <ChapterDistillationBar materialId={material.id} chapterId={readingChapterId} variant="pill" />
                </div>
              )}

              {!editing && (
                <div className={s.actions}>
                  {kind === 'image' ? (
                    <Button
                      variant="hero"
                      accent="live"
                      icon={<MessageSquareText />}
                      onClick={() => ask(`请查看图片《${title}》，先讲清整体结构，再按模块拆开详细解释这张图里的关键信息。`)}
                    >
                      让教练看图精讲
                    </Button>
                  ) : (
                    <>
                      <SplitAction
                        tone="ink"
                        accent="live"
                        icon={<GraduationCap />}
                        loading={learning}
                        label={alreadyPlanned ? '继续学习' : savedProposalId ? '查看学习方案' : '开始学这份资料'}
                        onClick={() => void learn()}
                        menu={{
                          ariaLabel: '更多学习方式',
                          items: [
                            { key: 'quiz', label: '出题考我', icon: <BookOpenText />, disabled: chapters.isLoading, onSelect: quiz },
                            { key: 'plan', label: '排学习计划', icon: <CalendarDays />, onSelect: discussPlan },
                            {
                              key: 'ask-coach',
                              label: '问教练',
                              icon: <MessageSquareText />,
                              onSelect: () => ask('请先帮我梳理这份资料的主线：它在解决什么问题、核心概念有哪些、我应该按什么顺序读？'),
                            },
                          ],
                        }}
                      />
                      <Button
                        variant="secondary"
                        icon={<BookOpenText />}
                        onClick={() => navigate(`/coach?material_id=${material.id}&reader=1`)}
                      >
                        对话精读
                      </Button>
                      <DistillationTogglePill
                        materialId={material.id}
                        expanded={distillExpanded}
                        onToggle={() => setDistillPanelChoice({ materialId: material.id, open: !distillExpanded })}
                      />
                    </>
                  )}
                </div>
              )}

              {hasInlineProjects && (
                <div className={s.projects}>
                  <span>项目</span>
                  {myProjects.length === 0 ? (
                    <button type="button" className={s.projectChip} onClick={() => setProjectsOpen(true)}>
                      未归入项目
                    </button>
                  ) : (
                    myProjects.map(p => (
                      <button key={p.id} type="button" className={s.projectChip} onClick={() => setProjectsOpen(true)} style={{ '--dot': p.color } as CSSProperties}>
                        <i aria-hidden />
                        {p.name}
                      </button>
                    ))
                  )}
                </div>
              )}
            </header>

            {!editing && kind !== 'image' && distillExpanded && (
              <BookDistillationBar
                materialId={material.id}
                data={distillOverview.data}
                onCollapse={() => setDistillPanelChoice({ materialId: material.id, open: false })}
              />
            )}

            {!editing && kind === 'pdf' && (
              <ScannedPdfOcrBar
                material={detail.data ?? material}
                chapters={chapters.data ?? []}
                currentPage={pdfViewMode === 'pdf' ? currentPdfPage : undefined}
              />
            )}

            {editing ? (
              <div className={s.editorHost}>
                <Suspense fallback={<Skeleton height={320} radius={10} />}>
                  <MarkdownLiveEditor
                    key={`editor-${material.id}`}
                    value={draftContent}
                    onChange={setDraftContent}
                    onUploadImage={uploadForEditor}
                    height="auto"
                    placeholder="开始记录笔记或文档内容…"
                  />
                </Suspense>
              </div>
            ) : kind === 'image' ? (
              <div className={s.imageOriginalWrap}>
                <img
                  src={materialFileUrl(material.id)}
                  alt={title}
                  className={s.imageOriginal}
                  decoding="async"
                  style={{ cursor: 'zoom-in' }}
                  title="点击放大查看原图"
                  role="button"
                  tabIndex={0}
                  onKeyDown={e => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      setImageLightboxOpen(true)
                    }
                  }}
                  onClick={() => setImageLightboxOpen(true)}
                />
                <ImageLightbox
                  open={imageLightboxOpen}
                  src={materialFileUrl(material.id)}
                  alt={title}
                  caption={title}
                  onClose={() => setImageLightboxOpen(false)}
                />
              </div>
            ) : kind === 'epub' ? (
              <div className={s.epubOriginal} data-material-prose-body="true">
                <EpubReader
                  key={material.id}
                  materialId={material.id}
                  title={title}
                  initialSectionIndex={epubSection}
                  locationRef={epubLocationRef}
                  marks={epubMarkList}
                  jumpTarget={epubJump}
                  onJumped={() => setEpubJump(null)}
                  onSelect={setEpubSelection}
                  onRelocated={(payload) => {
                    setEpubSection(payload.sectionIndex)
                    setEpubTotal(payload.total ?? 0)
                    writeEpubSection(material.id, payload.sectionIndex)
                  }}
                />
                {epubSelection && (
                  <div className={s.epubSelectionBar} data-testid="epub-selection-bar">
                    <span className={s.epubSelectionText}>
                      “{epubSelection.text.slice(0, 40)}{epubSelection.text.length > 40 ? '…' : ''}”
                    </span>
                    <button type="button" className={s.epubSelectionAction} onClick={() => void handleEpubHighlight()}>
                      高亮
                    </button>
                    <button type="button" className={s.epubSelectionAction} onClick={handleEpubAnnotate}>
                      批注
                    </button>
                    <button type="button" className={s.epubSelectionGhost} onClick={() => setEpubSelection(null)}>
                      取消
                    </button>
                  </div>
                )}
              </div>
            ) : hasOriginalPreview && pdfViewMode === 'pdf' ? (
              <div className={s.pdfOriginal} data-material-prose-body="true">
                <PdfCanvasViewer
                  key={`pdf-${material.id}`}
                  materialId={material.id}
                  sourceUrl={kind === 'pdf' ? undefined : materialPreviewPdfUrl(material.id)}
                  autoFallbackOn404={kind !== 'pdf'}
                  embedded
                  targetPage={pdfResumePage}
                  targetPageKey={pdfResumeKey}
                  onPageChange={handlePdfPageChange}
                  onFallbackText={() => setPdfViewMode('text')}
                  onAskCurrentPage={handleAskCurrentPdfPage}
                  marks={pdfMarkList}
                />
              </div>
            ) : detail.isLoading ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }} aria-busy="true" aria-label="正在加载正文">
                {[92, 100, 86, 97, 64].map((w, i) => (
                  <Skeleton key={i} width={`${w}%`} height={15} />
                ))}
              </div>
            ) : detail.isError ? (
              <Notice tone="danger" title="正文没能加载" actions={<Button size="sm" onClick={() => void detail.refetch()}>重试</Button>}>
                {getApiErrorMessage(detail.error, '暂时连不上服务器，请稍后重试。')}
              </Notice>
            ) : !content.trim() ? (
              isEditableDoc ? (
                <Empty
                  align="start"
                  icon={<FileText />}
                  title="这篇文档还是空的"
                  body="点击下方按钮进入编辑模式，直接撰写 Markdown 笔记或文档。"
                  actions={
                    <Button size="sm" variant="secondary" icon={<Pencil />} onClick={() => setEditing(true)}>
                      开始编辑
                    </Button>
                  }
                />
              ) : (
                <Empty
                  align="start"
                  icon={<FileText />}
                  title={parsing ? '正文还在解析' : '这份资料没有可显示的文字'}
                  body={parsing
                    ? '正在后台读取文件正文，读完会自动出现在这里；也可以直接切到原页先看。'
                    : parseStatus === 'failed'
                      ? '上传时没能从文件里读出文字，可能是扫描件或图片。'
                      : '文件里没有找到正文。'}
                />
              )
            ) : (
              <MaterialText materialId={material.id} content={shown} markdown={isMarkdown} outlineCount={outline.length} pdf={kind === 'pdf'} pdfHeadingIds={pdfHeadingIds} onOpenPdfPage={kind === 'pdf' ? jumpToPdfPage : undefined} />
            )}

            {!editing && !(hasOriginalPreview && pdfViewMode === 'pdf') && content.length > limit && (
              <div className={s.truncated}>
                <p>
                  还有约 {formatCount(textLength(content.slice(limit)))} 字没有显示。
                </p>
                <Button size="sm" variant="secondary" onClick={() => setLimit(l => l + RENDER_CHUNK)}>
                  继续显示
                </Button>
              </div>
            )}

            {!editing && (
              <HighlightLayer
                key={`hl-${material.id}-${pdfViewMode === 'pdf' ? 'pdf' : 'text'}`}
                containerRef={articleRef}
                highlights={highlights}
                onRemove={highlightId => void handleRemoveHighlight(highlightId)}
              />
            )}
          </article>

          {!editing && outline.length >= 2 && (
            <Outline
              items={outline}
              scrollRoot={scrollRef}
              chapters={chapters.data}
              onJump={handleOutlineJump}
              onReadingChapterChange={setReadingChapterId}
            />
          )}
        </div>
      </div>

      {!editing && tocOpen && outline.length >= 2 && (
        <div className={s.tocSheet}>
          <button type="button" className={s.tocBackdrop} aria-label="关闭目录" onClick={() => setTocOpen(false)} />
          <div className={s.tocPanel} role="dialog" aria-label="目录">
            <Outline
              items={outline}
              scrollRoot={scrollRef}
              chapters={chapters.data}
              onJump={entry => {
                handleOutlineJump(entry)
                setTocOpen(false)
              }}
              onReadingChapterChange={setReadingChapterId}
            />
          </div>
        </div>
      )}

      <ReaderMarksPanel
        open={marksOpen && !editing}
        bookmarks={bookmarks}
        highlights={highlights}
        annotations={annotations}
        onClose={() => setMarksOpen(false)}
        onJump={handleMarkJump}
        onDeleteBookmark={bookmarkId => void handleRemoveBookmark(bookmarkId)}
        onDeleteHighlight={highlightId => void handleRemoveHighlight(highlightId)}
        onDeleteAnnotation={annotationId => void handleRemoveAnnotation(annotationId)}
        onUpdateAnnotation={(annotationId, body) => handleUpdateAnnotation(annotationId, body)}
        insights={insights}
        onDeleteInsight={insightId => void handleRemoveInsight(insightId)}
        onJumpPage={jumpToPdfPage}
      />

      <ExtractionReportPanel
        materialId={material.id}
        open={reportOpen}
        onOpenChange={setReportOpen}
      />

      <PosterPreviewDialog
        materialId={material.id}
        open={posterOpen}
        onOpenChange={setPosterOpen}
      />

      {annotationDraft && createPortal(
        <div
          className={s.annotationSheet}
          data-testid="annotation-composer"
          style={{
            top: annotationDraft.top,
            left: annotationDraft.left,
          }}
          data-placement={annotationDraft.placement}
          role="dialog"
          aria-label="写批注"
        >
          <p className={s.annotationQuote}>“{annotationDraft.quote.slice(0, 90)}{annotationDraft.quote.length > 90 ? '…' : ''}”</p>
          <textarea
            className={s.annotationInput}
            value={annotationBody}
            autoFocus
            rows={3}
            maxLength={2000}
            placeholder="写下你的想法…"
            aria-label="批注内容"
            onChange={event => setAnnotationBody(event.target.value)}
          />
          <div className={s.annotationActions}>
            <button
              type="button"
              className={s.annotationGhost}
              onClick={() => {
                setAnnotationDraft(null)
                setAnnotationBody('')
              }}
            >
              取消
            </button>
            <button
              type="button"
              className={s.annotationPrimary}
              data-testid="annotation-save"
              disabled={!annotationBody.trim() || annotationSaving}
              onClick={() => void saveAnnotation()}
            >
              {annotationSaving ? '保存中…' : '保存批注'}
            </button>
          </div>
        </div>,
        document.body,
      )}

      <ProjectsDialog
        open={projectsOpen}
        onOpenChange={setProjectsOpen}
        material={material}
        projects={projects}
        onSave={async ids => {
          try {
            await onSetProjects(material, ids)
            toast.success('项目已更新', { description: '项目里的对话会自动参考这份资料。' })
            setProjectsOpen(false)
          } catch (error) {
            toast.error(getApiErrorMessage(error, '更新项目失败'))
          }
        }}
      />

      {quizChapterId != null && <ChapterQuizDialog open onOpenChange={value => !value && setQuizChapterId(null)} chapterId={quizChapterId} studySessionId={currentStudy.data?.session?.chapter_id === quizChapterId ? currentStudy.data.session.id : undefined} />}
      <PlanProposalSheet
        key={proposalId ?? 'closed'}
        proposalId={proposalId}
        analysis={studyResult ? {
          status: studyResult.status, ai: studyResult.ai,
          chapterCount: studyResult.chapter_count,
          withoutPoints: studyResult.coverage.chapters - studyResult.coverage.chapters_with_points,
        } : null}
        onClose={() => setProposalId(null)}
        onDiscuss={discussPlan}
        onStartLesson={route => navigate(route)}
        onConfirmed={result => {
          const firstChapterId = result.first_task?.chapter_id
          setNextStudyRoute(
            firstChapterId
              ? `/lesson/${result.goal_id}/${firstChapterId}`
              : result.goal.material_id
                ? `/materials/${result.goal.material_id}`
                : '/today',
          )
          setAlreadyPlanned(true)
        }}
      />

      <SelectionPopover
        target={selectionTarget}
        actions={selectionActions}
        onDismiss={dismissSelection}
      />

      <Confirm
        open={removing}
        onOpenChange={setRemoving}
        tone="danger"
        title={`删除「${title}」？`}
        description="资料原文、检索索引和章节将被删除，无法恢复。你的笔记、学习目标和任务都会保留。"
        confirmLabel="删除资料"
        onConfirm={async () => {
          try {
            await onRemove(material)
            toast.success('资料已删除')
          } catch (error) {
            toast.error(getApiErrorMessage(error, '删除失败'))
            throw error
          }
        }}
      />
    </section>
  )
})

