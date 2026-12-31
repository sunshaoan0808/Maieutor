import { useState, type FormEvent } from 'react'
import { Download, ExternalLink, FileText, Loader2, Search } from 'lucide-react'
import { Button, IconButton } from '../../ui/controls'
import { Input } from '../../ui/forms'
import { Dialog } from '../../ui/overlays'
import { toast } from '../../ui/toast'
import { getApiErrorMessage } from '../../services/apiClient'
import { importPaper, searchPapers, type PaperCandidate } from './paperApi'
import s from './PaperSearchDialog.module.css'

export function PaperSearchDialog({
  open,
  onOpenChange,
  onImported,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onImported: (materialId: number) => void
}) {
  const [query, setQuery] = useState('')
  const [items, setItems] = useState<PaperCandidate[]>([])
  const [searching, setSearching] = useState(false)
  const [searched, setSearched] = useState(false)
  const [error, setError] = useState('')
  const [importingId, setImportingId] = useState<string | null>(null)

  const runSearch = async (event?: FormEvent) => {
    event?.preventDefault()
    const text = query.trim()
    if (text.length < 2 || searching) return
    setSearching(true)
    setError('')
    try {
      const res = await searchPapers(text)
      setItems(res.items)
      setSearched(true)
    } catch (err) {
      setError(getApiErrorMessage(err, '论文检索失败，请稍后重试'))
      setItems([])
      setSearched(true)
    } finally {
      setSearching(false)
    }
  }

  const handleImport = async (paper: PaperCandidate) => {
    if (!paper.pdf_url || importingId) return
    setImportingId(paper.paper_id)
    try {
      const res = await importPaper({ title: paper.title, pdf_url: paper.pdf_url, sync_to_rag: true })
      toast.success(res.duplicate ? '这篇论文已经在资料库了' : '论文已下载并加入资料库，可以开始学习')
      onImported(res.id)
    } catch (err) {
      toast.error(getApiErrorMessage(err, '论文下载失败，请稍后重试'))
    } finally {
      setImportingId(null)
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={next => !importingId && onOpenChange(next)}
      width={44}
      title="搜索论文"
      description="检索 OpenAlex（失败时回退 arXiv），把开放获取 PDF 直接下载为学习资料。"
    >
      <div className={s.wrap}>
        <form className={s.searchRow} onSubmit={event => void runSearch(event)}>
          <Input
            size="sm"
            prefix={<Search />}
            placeholder="输入论文标题、主题或关键词（英文更准）"
            aria-label="搜索论文关键词"
            value={query}
            onChange={event => setQuery(event.target.value)}
            suffix={
              query ? (
                <IconButton label="清空" size="sm" noTooltip onClick={() => setQuery('')}>
                  ×
                </IconButton>
              ) : undefined
            }
          />
          <Button
            type="submit"
            variant="primary"
            size="sm"
            loading={searching}
            disabled={query.trim().length < 2 || searching}
          >
            搜索
          </Button>
        </form>

        {error && <div className={s.error} role="alert">{error}</div>}

        {!searched && !searching && (
          <div className={s.hint}>
            <FileText />
            <span>例如：retrieval augmented generation、diffusion models、graph neural networks</span>
          </div>
        )}

        {searching && (
          <div className={s.state} aria-busy="true">
            <Loader2 className={s.spin} />
            正在检索论文…
          </div>
        )}

        {searched && !searching && !error && items.length === 0 && (
          <div className={s.state}>没有找到匹配的论文，换个关键词试试。</div>
        )}

        {items.length > 0 && (
          <ul className={s.results} aria-label="论文搜索结果">
            {items.map(paper => {
              const importing = importingId === paper.paper_id
              const meta = [
                paper.authors.length > 0 ? paper.authors.join(', ') : '',
                paper.year ? String(paper.year) : '',
                paper.venue || '',
              ].filter(Boolean).join(' · ')
              return (
                <li key={`${paper.source}:${paper.paper_id}`} className={s.item}>
                  <div className={s.itemMain}>
                    <a
                      className={s.title}
                      href={paper.landing_url || paper.pdf_url || '#'}
                      target="_blank"
                      rel="noreferrer noopener"
                    >
                      {paper.title}
                    </a>
                    <div className={s.meta}>
                      {meta}
                      {paper.cited_by_count > 0 ? ` · 被引 ${paper.cited_by_count}` : ''}
                      {paper.source === 'arxiv' ? ' · arXiv' : ''}
                    </div>
                    {paper.abstract && <p className={s.abstract}>{paper.abstract}</p>}
                    <div className={s.itemActions}>
                      {paper.pdf_url ? (
                        <Button
                          variant="primary"
                          size="sm"
                          icon={<Download />}
                          loading={importing}
                          disabled={Boolean(importingId)}
                          onClick={() => void handleImport(paper)}
                        >
                          {importing ? '下载中…' : '下载并学习'}
                        </Button>
                      ) : (
                        <span className={s.noPdf}>无开放获取 PDF</span>
                      )}
                      {paper.landing_url && (
                        <a
                          className={s.openLink}
                          href={paper.landing_url}
                          target="_blank"
                          rel="noreferrer noopener"
                        >
                          <ExternalLink />
                          打开原文
                        </a>
                      )}
                    </div>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </div>
    </Dialog>
  )
}
