import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { BookOpen, ExternalLink, FileText, GitBranch, MessageCircleQuestion, MessageSquareText, NotebookPen, Sparkles, X } from 'lucide-react'
import { qk } from '../../app/queryClient'
import { tr, trf } from '../../i18n'
import { getMaterial, listMaterials, materialAssetUrl, materialFileUrl, type MaterialItem } from '../../services/materialApi'
import { Button, Empty, IconButton, Skeleton } from '../../ui'
import { ImageLightbox } from '../../ui/ImageLightbox'
import { Prose } from '../../ui/Prose'
import { PdfCanvasViewer } from '../materials/PdfCanvasViewer'
import { displayTitle, kindOf, outlineOf, stripLeadingTitle } from '../materials/materialModel'
import s from './sourceReader.module.css'

export interface ReaderSelectionAction {
  text: string
  material: MaterialItem
  page?: number
}

interface SourceReaderPanelProps {
  materialId: number | null
  targetPage?: number | null
  targetPageKey?: number
  onSelectMaterial: (id: number | null) => void
  onClose: () => void
  onOpenInLibrary: (id: number) => void
  onAskSelection: (payload: ReaderSelectionAction) => void
  onDeepReadSelection: (payload: ReaderSelectionAction) => void
  onQuoteSelection: (payload: ReaderSelectionAction) => void
  onSideAskSelection?: (payload: ReaderSelectionAction) => void
  onQuickSkill: (skillId: 'deepread' | 'mindmap', material: MaterialItem) => void
  onResizeStart?: (clientX: number) => void
}

export function SourceReaderPanel({
  materialId,
  targetPage,
  targetPageKey,
  onSelectMaterial,
  onClose,
  onOpenInLibrary,
  onAskSelection,
  onDeepReadSelection,
  onQuoteSelection,
  onSideAskSelection,
  onQuickSkill,
  onResizeStart,
}: SourceReaderPanelProps) {
  const list = useQuery({
    queryKey: qk.materials,
    queryFn: () => listMaterials(200),
    staleTime: 30_000,
  })
  const materials = list.data ?? []

  useEffect(() => {
    if (materialId == null && materials.length > 0) {
      onSelectMaterial(materials[0].id)
    }
  }, [materialId, materials, onSelectMaterial])

  const currentSummary = materials.find(m => m.id === materialId) ?? null
  const detail = useQuery({
    queryKey: ['materials', 'detail', materialId ?? 0],
    queryFn: () => getMaterial(materialId!),
    enabled: materialId != null,
    staleTime: 5 * 60_000,
  })

  const material = detail.data ?? currentSummary
  const kind = material ? kindOf(material) : 'other'
  const isPdf = kind === 'pdf'
  const isImage = kind === 'image' || material?.content_status === 'image'
  const [pdfMode, setPdfMode] = useState<'pdf' | 'text'>('pdf')
  const [imageLightboxOpen, setImageLightboxOpen] = useState(false)
  const [selection, setSelection] = useState<{ text: string; page?: number } | null>(null)
  const [showOutline, setShowOutline] = useState(false)
  const bodyRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    setPdfMode('pdf')
    setImageLightboxOpen(false)
    setSelection(null)
    setShowOutline(false)
  }, [materialId])

  useEffect(() => {
    if (targetPage && targetPage >= 1) {
      setPdfMode('pdf')
    }
  }, [targetPage, targetPageKey])

  const rawText = detail.data?.content ?? ''
  const textContent = useMemo(
    () => (material && kind === 'md' ? stripLeadingTitle(rawText, material.title) : rawText),
    [material, kind, rawText],
  )
  const outline = useMemo(() => outlineOf(textContent, 40), [textContent])

  const captureTextSelection = () => {
    if (!bodyRef.current) return
    const sel = window.getSelection()
    if (!sel || sel.isCollapsed) return
    if (!sel.anchorNode || !bodyRef.current.contains(sel.anchorNode)) return
    const picked = sel.toString().replace(/\s+/g, ' ').trim()
    if (picked.length >= 2) setSelection({ text: picked.slice(0, 1200) })
  }

  const jumpToOutlineEntry = (entry: { line: number; text: string }, entryIndex: number) => {
    const container = bodyRef.current
    if (!container) return
    const normalize = (value: string) => value.replace(/\s+/g, ' ').trim()
    const targetText = normalize(entry.text)
    let occurrence = 0
    for (let i = 0; i < entryIndex; i++) {
      if (normalize(outline[i]?.text ?? '') === targetText) occurrence += 1
    }
    const headings = [...container.querySelectorAll<HTMLElement>('h1, h2, h3, h4, h5, h6')]
    const matches = headings.filter(el => normalize(el.textContent ?? '') === targetText)
    const matchedHeading = matches[occurrence] ?? matches[0]
    if (matchedHeading) {
      const containerTop = container.getBoundingClientRect().top
      const headingTop = matchedHeading.getBoundingClientRect().top
      if (containerTop !== 0 || headingTop !== 0) {
        container.scrollTo({
          top: Math.max(0, headingTop - containerTop + container.scrollTop - 16),
          behavior: 'smooth',
        })
      } else if (typeof matchedHeading.scrollIntoView === 'function') {
        matchedHeading.scrollIntoView({ block: 'start', behavior: 'smooth' })
      }
      setShowOutline(false)
      return
    }
    const totalLines = Math.max(1, textContent.split(/\r?\n/).length)
    const ratio = entry.line / totalLines
    container.scrollTop = Math.max(0, ratio * container.scrollHeight - 40)
    setShowOutline(false)
  }

  return (
    <aside className={s.panel} aria-label={tr('精读原文面板')}>
      {onResizeStart && (
        <div
          className={s.resizeHandle}
          role="separator"
          aria-orientation="vertical"
          aria-label={tr('拖动调整精读区宽度')}
          onPointerDown={e => {
            e.preventDefault()
            onResizeStart(e.clientX)
          }}
        />
      )}

      <header className={s.head}>
        <div className={s.headTop}>
          <span className={s.titleBadge}>
            <BookOpen size={14} aria-hidden />
            <span>{tr('精读原文')}</span>
          </span>
          <select
            aria-label={tr('选择精读资料')}
            className={s.select}
            value={materialId ?? ''}
            onChange={e => onSelectMaterial(e.target.value ? Number(e.target.value) : null)}
            disabled={materials.length === 0}
          >
            {materials.length === 0 ? (
              <option value="">{tr('暂无资料')}</option>
            ) : (
              materials.map(item => (
                <option key={item.id} value={item.id}>
                  {displayTitle(item.title)}
                </option>
              ))
            )}
          </select>
          {material && (
            <IconButton label={tr('在资料库打开')} onClick={() => onOpenInLibrary(material.id)}>
              <ExternalLink size={15} />
            </IconButton>
          )}
          <IconButton label={tr('关闭精读面板')} onClick={onClose}>
            <X size={16} />
          </IconButton>
        </div>

        {material && (
          <div className={s.subBar}>
            {isPdf && (
              <div className={s.modeTabs} role="tablist" aria-label={tr('PDF 查看方式')}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={pdfMode === 'pdf'}
                  className={pdfMode === 'pdf' ? `${s.modeTab} ${s.modeTabActive}` : s.modeTab}
                  onClick={() => setPdfMode('pdf')}
                >
                  {tr('原件 PDF')}
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={pdfMode === 'text'}
                  className={pdfMode === 'text' ? `${s.modeTab} ${s.modeTabActive}` : s.modeTab}
                  onClick={() => setPdfMode('text')}
                >
                  {tr('提取文本')}
                </button>
              </div>
            )}
            {(!isPdf || pdfMode === 'text') && outline.length >= 2 && (
              <button
                type="button"
                className={s.pillBtn}
                aria-expanded={showOutline}
                onClick={() => setShowOutline(v => !v)}
              >
                <FileText size={13} aria-hidden />
                <span>{showOutline ? tr('收起目录') : tr('章节目录')}</span>
              </button>
            )}
            <div className={s.quickActions}>
              <button
                type="button"
                className={s.pillBtn}
                onClick={() => onQuickSkill('deepread', material)}
              >
                <Sparkles size={13} aria-hidden />
                <span>{tr('精读这份资料')}</span>
              </button>
              <button
                type="button"
                className={s.pillBtn}
                onClick={() => onQuickSkill('mindmap', material)}
              >
                <GitBranch size={13} aria-hidden />
                <span>{tr('思维导图')}</span>
              </button>
            </div>
          </div>
        )}
      </header>

      {showOutline && outline.length >= 2 && (
        <nav className={s.outline} aria-label={tr('文档目录')}>
          {outline.map((entry, idx) => (
            <button
              key={`${entry.line}-${idx}`}
              type="button"
              className={s.outlineItem}
              data-level={entry.level}
              title={entry.text}
              style={{ paddingLeft: `${0.6 + (entry.level - 1) * 0.7}rem` }}
              onClick={() => jumpToOutlineEntry(entry, idx)}
            >
              {entry.text}
            </button>
          ))}
        </nav>
      )}

      <div className={s.content}>
        {list.isPending ? (
          <div className={s.pad}>
            <Skeleton width="60%" height={18} />
            <Skeleton width="95%" height={14} style={{ marginTop: 12 }} />
            <Skeleton width="88%" height={14} style={{ marginTop: 8 }} />
          </div>
        ) : !material ? (
          <div className={s.pad}>
            <Empty
              icon={<BookOpen />}
              title={tr('还没有可精读的资料')}
              body={tr('先去资料库上传 PDF、Markdown、Word 或 TXT 资料，就能在这里边读原文边向教练提问。')}
              actions={
                <Button size="sm" variant="secondary" onClick={() => onOpenInLibrary(0)}>
                  {tr('去上传资料')}
                </Button>
              }
            />
          </div>
        ) : isImage ? (
          <div className={s.imagePreviewWrap}>
            <img
              src={materialFileUrl(material.id)}
              alt={displayTitle(material.title)}
              className={s.imagePreview}
              title={tr('点击放大查看原图')}
              onClick={() => setImageLightboxOpen(true)}
            />
            <ImageLightbox
              open={imageLightboxOpen}
              src={materialFileUrl(material.id)}
              alt={displayTitle(material.title)}
              caption={displayTitle(material.title)}
              onClose={() => setImageLightboxOpen(false)}
            />
          </div>
        ) : isPdf && pdfMode === 'pdf' ? (
          <PdfCanvasViewer
            materialId={material.id}
            targetPage={targetPage}
            targetPageKey={targetPageKey}
            onFallbackText={() => setPdfMode('text')}
            onSelection={(text, page) => setSelection({ text, page })}
          />
        ) : detail.isPending ? (
          <div className={s.pad}>
            <Skeleton width="70%" height={18} />
            <Skeleton width="100%" height={14} style={{ marginTop: 12 }} />
            <Skeleton width="92%" height={14} style={{ marginTop: 8 }} />
          </div>
        ) : !textContent.trim() ? (
          <div className={s.pad}>
            <Empty
              icon={<FileText />}
              title={tr('没有可显示的文本内容')}
              body={tr('如果这是扫描版 PDF，请切换到「原件 PDF」查看页面内容。')}
            />
          </div>
        ) : (
          <div className={s.textScroll} ref={bodyRef} onMouseUp={captureTextSelection}>
            {kind === 'md' || kind === 'html' || kind === 'docx' || kind === 'pptx' || kind === 'epub' ? (
              <Prose resolveImageSrc={material?.id ? src => materialAssetUrl(material.id, src) : undefined}>{textContent}</Prose>
            ) : (
              <div className={s.plainText}>{textContent}</div>
            )}
          </div>
        )}
      </div>

      {material && selection && (
        <div className={s.selectionBar} role="region" aria-label={tr('划词操作')}>
          <div className={s.selectionPreview}>
            <span className={s.selectionTag}>
              {selection.page ? trf('第 {0} 页选段', [selection.page]) : tr('已选中原文')}
            </span>
            <p>{selection.text}</p>
            <button
              type="button"
              className={s.clearSel}
              aria-label={tr('取消选中')}
              onClick={() => setSelection(null)}
            >
              <X size={13} aria-hidden />
            </button>
          </div>
          <div className={s.selectionBtns}>
            <Button
              size="sm"
              variant="primary"
              icon={<Sparkles />}
              onClick={() => {
                onDeepReadSelection({ text: selection.text, material, page: selection.page })
                setSelection(null)
              }}
            >
              {tr('精读这段')}
            </Button>
            <Button
              size="sm"
              variant="secondary"
              icon={<MessageSquareText />}
              onClick={() => {
                onAskSelection({ text: selection.text, material, page: selection.page })
                setSelection(null)
              }}
            >
              {tr('问教练')}
            </Button>
            {onSideAskSelection && (
              <Button
                size="sm"
                variant="soft"
                icon={<MessageCircleQuestion />}
                onClick={() => {
                  onSideAskSelection({ text: selection.text, material, page: selection.page })
                  setSelection(null)
                }}
              >
                {tr('临时小窗')}
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              icon={<NotebookPen />}
              onClick={() => {
                onQuoteSelection({ text: selection.text, material, page: selection.page })
                setSelection(null)
              }}
            >
              {tr('摘录笔记')}
            </Button>
          </div>
        </div>
      )}
    </aside>
  )
}
