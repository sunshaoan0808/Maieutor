import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { FileText, RefreshCw, Search } from 'lucide-react'
import { Button, Input } from '../../ui'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  searchMaterialContent,
  type MaterialSearchHit,
  type MaterialSearchResponse,
} from '../../services/materialSearchApi'
import s from './materials.module.css'

const PAGE_SIZE = 20

interface MaterialSearchPanelProps {
  materialId: number
  onClose: () => void
  onJump: (hit: MaterialSearchHit, query: string) => void
}

type SearchStatus = 'idle' | 'loading' | 'success' | 'error'

const panelStyle = {
  display: 'flex',
  flexDirection: 'column' as const,
  gap: '0.5rem',
  minWidth: 0,
  maxWidth: '100%',
  boxSizing: 'border-box' as const,
  margin: '0 0.75rem 0.75rem',
  padding: '0.75rem',
  border: '1px solid var(--mx-border)',
  borderRadius: '12px',
  background: 'var(--mx-surface)',
  boxShadow: 'var(--mx-shadow-sm)',
}

const rowStyle = {
  display: 'flex',
  alignItems: 'center',
  gap: '0.5rem',
  minWidth: 0,
}

const metaStyle = {
  margin: 0,
  color: 'var(--mx-text-3)',
  fontSize: 'var(--mx-type-caption)',
  lineHeight: 1.5,
}

export function MaterialSearchPanel({ materialId, onClose, onJump }: MaterialSearchPanelProps) {
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<MaterialSearchResponse | null>(null)
  const [status, setStatus] = useState<SearchStatus>('idle')
  const [error, setError] = useState('')
  const [lastQuery, setLastQuery] = useState('')
  const requestRef = useRef(0)

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  const runSearch = useCallback(async (term: string, offset = 0, append = false) => {
    const requestId = ++requestRef.current
    setStatus('loading')
    setError('')
    try {
      const data = await searchMaterialContent(materialId, term, {
        limit: PAGE_SIZE,
        offset,
      })
      if (requestId !== requestRef.current) return
      setResult(current => (
        append && current && current.query === data.query
          ? { ...data, items: [...current.items, ...data.items] }
          : data
      ))
      setStatus('success')
    } catch (err) {
      if (requestId !== requestRef.current) return
      setError(getApiErrorMessage(err, '搜索失败，请重试'))
      setStatus('error')
    }
  }, [materialId])

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const term = query.trim()
    if (!term) {
      setResult(null)
      setLastQuery('')
      setStatus('idle')
      setError('')
      return
    }
    setLastQuery(term)
    void runSearch(term, 0, false)
  }

  const retry = () => {
    if (!lastQuery) return
    void runSearch(lastQuery, 0, false)
  }

  const searchedTerm = result?.query || lastQuery
  const loading = status === 'loading'

  return (
    <section
      id="material-search-panel"
      data-material-search-panel="true"
      role="search"
      aria-label="搜正文"
      style={panelStyle}
    >
      <form onSubmit={submit} style={rowStyle}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <Input
            autoFocus
            size="sm"
            prefix={<Search aria-hidden />}
            value={query}
            onChange={event => setQuery(event.target.value)}
            placeholder="在正文里搜索…"
            aria-label="搜索正文关键词"
          />
        </div>
        <Button
          type="submit"
          size="sm"
          variant="secondary"
          icon={<Search aria-hidden />}
          loading={loading}
          style={{ flex: 'none', whiteSpace: 'nowrap' }}
        >
          搜索
        </Button>
      </form>

      {status === 'error' && (
        <div
          role="alert"
          style={{
            ...rowStyle,
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            color: 'var(--mx-danger)',
            fontSize: 'var(--mx-type-caption)',
          }}
        >
          <span>{error}</span>
          <Button size="sm" variant="secondary" icon={<RefreshCw aria-hidden />} onClick={retry}>
            重试
          </Button>
        </div>
      )}

      {status === 'success' && result && result.total === 0 && (
        <p style={metaStyle}>正文里没有找到「{searchedTerm}」</p>
      )}

      {result && result.total > 0 && (
        <>
          <p style={metaStyle} aria-live="polite">
            共 {result.total} 条命中
          </p>
          <ul
            className={s.hits}
            style={{ maxHeight: '42vh', overflowY: 'auto', padding: 0 }}
          >
            {result.items.map(hit => (
              <li key={`${hit.index}-${hit.offset}`}>
                <button
                  type="button"
                  data-material-search-result="true"
                  className={s.hit}
                  onClick={() => onJump(hit, result.query)}
                >
                  <span className={s.hitTitle}>
                    <FileText aria-hidden />
                    第 {hit.index + 1} 条 / 共 {result.total} 条
                    {hit.page_no != null && (
                      <span className={s.projectChip}>第 {hit.page_no} 页</span>
                    )}
                  </span>
                  <span
                    className={s.hitText}
                    dangerouslySetInnerHTML={{ __html: hit.snippet }}
                  />
                </button>
              </li>
            ))}
          </ul>
          {result.truncated && (
            <Button
              size="sm"
              variant="secondary"
              loading={loading}
              onClick={() => void runSearch(result.query, result.items.length, true)}
            >
              加载更多
            </Button>
          )}
        </>
      )}
    </section>
  )
}
