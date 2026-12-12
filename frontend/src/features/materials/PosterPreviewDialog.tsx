import { useEffect, useState } from 'react'
import { Button, Dialog, Notice } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  generatePoster,
  listPosterSections,
  posterUrl,
  type PosterResult,
  type PosterSection,
} from '../../services/posterApi'

export interface PosterPreviewDialogProps {
  materialId: number
  /** 指定章节序号时直接生成该章海报；不传则先让用户从章节列表里挑一章 */
  section?: number | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

/**
 * 章节知识海报：点「生成海报」才 POST（同章第二次会命中服务端缓存），
 * 成功后展示 1080x1440 预览并提供下载。文字全部由后端排版，前端只负责展示。
 */
export function sectionLabel(item: PosterSection): string {
  // 后端标题已是「第 1 章 …」就别再前缀章节号；无章节资料是「全文（页 a–b）」，按段编号更诚实
  const titled = /^\s*(第\s*[0-9一二三四五六七八九十百]+\s*[章节篇]|ch(?:apter)?\s*\d+)/i.test(item.title)
  return titled ? item.title : `第 ${item.index} 段 · ${item.title}`
}

export function PosterPreviewDialog({ materialId, section, open, onOpenChange }: PosterPreviewDialogProps) {
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<PosterResult | null>(null)
  const [activeSection, setActiveSection] = useState<number | null>(section ?? null)
  const [sections, setSections] = useState<PosterSection[] | null>(null)
  const activeLabel = sections?.find(item => item.index === activeSection)?.title ?? null

  useEffect(() => {
    setActiveSection(section ?? null)
  }, [section])

  useEffect(() => {
    if (!open) setError('')
  }, [open])

  useEffect(() => {
    setResult(null)
    setError('')
  }, [materialId, section])

  // 拉同一套切分的章节表：选章时要列表，指定章节时也用来显示章节标题
  useEffect(() => {
    if (!open) return
    let cancelled = false
    listPosterSections(materialId)
      .then(rows => {
        if (!cancelled) setSections(rows)
      })
      .catch(() => {
        if (!cancelled) setSections([])
      })
    return () => {
      cancelled = true
    }
  }, [open, materialId, section])

  const url = activeSection != null ? posterUrl(materialId, activeSection) : ''

  const generate = async (target: number | null = activeSection) => {
    if (loading || target == null) return
    setActiveSection(target)
    setLoading(true)
    setError('')
    try {
      setResult(await generatePoster(materialId, target))
    } catch (err) {
      setError(getApiErrorMessage(err, '海报生成失败，请稍后重试'))
    } finally {
      setLoading(false)
    }
  }

  const picker = (
    <div data-testid="poster-section-picker" style={{ display: 'grid', gap: 6 }}>
      {sections == null && <p style={{ margin: 0, color: 'var(--mx-text-3)' }}>正在读取章节…</p>}
      {sections != null && sections.length === 0 && (
        <p style={{ margin: 0, color: 'var(--mx-text-3)' }}>这份资料还没有可切分的章节，先解析正文。</p>
      )}
      {sections?.map(item => (
        <button
          key={item.index}
          type="button"
          data-testid={`poster-section-${item.index}`}
          disabled={loading}
          onClick={() => void generate(item.index)}
          style={{
            display: 'flex',
            alignItems: 'baseline',
            justifyContent: 'space-between',
            gap: 10,
            width: '100%',
            padding: '0.55rem 0.7rem',
            textAlign: 'left',
            cursor: loading ? 'progress' : 'pointer',
            border: '1px solid var(--mx-border)',
            borderRadius: 10,
            background: 'var(--mx-surface)',
            color: 'var(--mx-text)',
          }}
        >
          <span style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
            {sectionLabel(item)}
          </span>
          <span style={{ flexShrink: 0, color: 'var(--mx-text-3)', fontSize: 'var(--mx-type-caption)' }}>
            {item.chars.toLocaleString()} 字
          </span>
        </button>
      ))}
    </div>
  )

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="知识海报"
      description={
        activeSection != null
          ? `${activeLabel ?? `第 ${activeSection} 段`} · 1080×1440 · 可保存到手机`
          : '选一章，服务端排版成 1080×1440 的可保存海报'
      }
      width={42}
      footer={
        <>
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
          {activeSection != null && (
            <Button variant="primary" loading={loading} onClick={() => void generate()}>
              {result ? '重新生成' : '生成海报'}
            </Button>
          )}
        </>
      }
    >
      {error && <Notice tone="warning">{error}</Notice>}
      {result ? (
        <div data-testid="poster-preview">
          <img
            data-testid="poster-image"
            src={url}
            alt={`第 ${activeSection} 章知识海报`}
            style={{ width: '100%', height: 'auto', borderRadius: 12, border: '1px solid var(--border, #e5e7eb)' }}
          />
          <p style={{ marginTop: 12 }}>
            <a data-testid="poster-download" href={url} download={`poster-${materialId}-${activeSection}.png`}>
              下载海报
            </a>
            {result.cached ? ' · 已使用缓存' : ''}
          </p>
        </div>
      ) : section != null ? (
        <p>把本章正文提炼成 3-6 条要点和关键术语，由服务端排版成一张可保存的海报。</p>
      ) : (
        picker
      )}
    </Dialog>
  )
}
