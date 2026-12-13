import { useCallback, useEffect, useRef, useState } from 'react'
import { BookOpen, Copy, Loader2, RefreshCw, X } from 'lucide-react'

import { tr } from '../../i18n'
import {
  DEEPREAD_MODES,
  fetchDeepreadCache,
  streamDeepread,
  type DeepreadCache,
  type DeepreadMode,
} from '../../services/deepreadApi'
import { Prose } from '../../ui/Prose'
import s from './sourceReader.module.css'

interface Props {
  materialId: number
  title: string
}

/**
 * 全书精读：先读已落库的成品，没有才生成。
 * 打开面板只发 GET，不会触发 SSE；只有点「重新生成」或「开始精读」才跑模型。
 */
export function DeepreadRunButton({ materialId, title }: Props) {
  const [open, setOpen] = useState(false)
  const [mode, setMode] = useState<DeepreadMode>('concat')
  const [running, setRunning] = useState(false)
  const [done, setDone] = useState(0)
  const [total, setTotal] = useState(0)
  const [sections, setSections] = useState(0)
  const [note, setNote] = useState<{ id: number; title: string } | null>(null)
  const [preview, setPreview] = useState('')
  const [error, setError] = useState('')
  const [cache, setCache] = useState<DeepreadCache | null>(null)
  const [loadingCache, setLoadingCache] = useState(false)
  const [cacheError, setCacheError] = useState('')
  const [copied, setCopied] = useState(false)
  const ctrl = useRef<AbortController | null>(null)

  useEffect(() => () => ctrl.current?.abort(), [])

  useEffect(() => {
    if (!open) return
    let cancelled = false
    setLoadingCache(true)
    setCacheError('')
    fetchDeepreadCache({ materialId })
      .then(data => {
        if (cancelled) return
        if (data.note_id !== null && data.content) {
          setCache(data)
          if (data.mode) setMode(data.mode)
        } else {
          setCache(null)
        }
      })
      .catch(err => {
        if (!cancelled) setCacheError(err instanceof Error ? err.message : tr('精读成品读取失败'))
      })
      .finally(() => {
        if (!cancelled) setLoadingCache(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, materialId])

  const run = useCallback(async () => {
    ctrl.current?.abort()
    const controller = new AbortController()
    ctrl.current = controller
    setRunning(true)
    setError('')
    setNote(null)
    setPreview('')
    setDone(0)
    setTotal(0)
    let generated = false
    try {
      await streamDeepread({
        materialId,
        mode,
        signal: controller.signal,
        onEvent: event => {
          if (event.type === 'start') {
            // 起手只报章节数，批数等第一次 progress 再说，避免进度条拿 450 当分母
            setSections(event.sections ?? 0)
          } else if (event.type === 'progress') {
            setDone(event.done ?? 0)
            if (event.total) setTotal(event.total)
          } else if (event.type === 'note' && event.note) {
            setNote(event.note)
          } else if (event.type === 'final') {
            generated = true
            setPreview((event.content ?? '').slice(0, 1200))
          } else if (event.type === 'error') {
            setError(event.message || tr('精读失败'))
          }
        },
      })
      if (generated && !controller.signal.aborted) {
        try {
          const fresh = await fetchDeepreadCache({ materialId, mode })
          if (!controller.signal.aborted && fresh.note_id !== null && fresh.content) {
            setCache(fresh)
            setPreview('')
          }
        } catch {
          // 刷新成品失败时保留本次 SSE 正文，不打断用户
        }
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(err instanceof Error ? err.message : tr('精读失败'))
      }
    } finally {
      if (!controller.signal.aborted) setRunning(false)
    }
  }, [materialId, mode])

  const copy = useCallback(async () => {
    if (!cache?.content) return
    try {
      await navigator.clipboard.writeText(cache.content)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1400)
    } catch {
      setCacheError(tr('复制失败，请手动选中复制'))
    }
  }, [cache])

  const progressText = running
    ? total > 0
      ? `${tr('精读第')} ${done}/${total} ${tr('段…')}`
      : sections > 0
        ? `${tr('已切出')} ${sections} ${tr('段，正在首批调用…')}`
        : tr('正在拆分章节…')
    : ''

  const showingCache = !running && !preview && Boolean(cache?.content)

  return (
    <div className={s.deepreadWrap}>
      <button
        type="button"
        className={s.pillBtn}
        aria-expanded={open}
        onClick={() => setOpen(v => !v)}
      >
        <BookOpen size={13} aria-hidden />
        <span>{tr('全书精读')}</span>
      </button>

      {open && (
        <div className={s.deepreadPanel} role="dialog" aria-label={tr('全书精读')}>
          <div className={s.deepreadHead}>
            <strong>{`${tr('精读')}《${title}》`}</strong>
            <button type="button" className={s.deepreadClose} onClick={() => setOpen(false)} aria-label={tr('关闭')}>
              <X size={13} aria-hidden />
            </button>
          </div>
          {loadingCache && <p className={s.deepreadNote}>{tr('正在读取已生成的精读…')}</p>}
          {cacheError && !showingCache && <p className={s.deepreadError}>{cacheError}</p>}
          {showingCache && cache && (
            <>
              {cache.stale && <p className={s.deepreadStale}>{tr('资料已更新，建议重新生成')}</p>}
              <div className={s.deepreadActions}>
                <button type="button" className={s.deepreadAction} onClick={run} disabled={running}>
                  <RefreshCw size={13} aria-hidden />
                  <span>{tr('重新生成')}</span>
                </button>
                <button type="button" className={s.deepreadAction} onClick={copy}>
                  <Copy size={13} aria-hidden />
                  <span>{copied ? tr('已复制') : tr('复制')}</span>
                </button>
              </div>
              <div className={s.deepreadCached}>
                <Prose>{cache.content ?? ''}</Prose>
              </div>
            </>
          )}
          {!showingCache && (
            <>
              <div className={s.deepreadModes} role="radiogroup" aria-label={tr('精读方式')}>
                {DEEPREAD_MODES.map(item => (
                  <button
                    key={item.id}
                    type="button"
                    role="radio"
                    aria-checked={mode === item.id}
                    className={mode === item.id ? `${s.deepreadMode} ${s.deepreadModeActive}` : s.deepreadMode}
                    onClick={() => setMode(item.id)}
                    disabled={running}
                    title={tr(item.hint)}
                  >
                    <span>{tr(item.label)}</span>
                    <small>{tr(item.hint)}</small>
                  </button>
                ))}
              </div>
              <button type="button" className={s.deepreadStart} onClick={run} disabled={running}>
                {running ? <Loader2 size={13} className={s.spin} aria-hidden /> : <BookOpen size={13} aria-hidden />}
                <span>{running ? progressText : tr('开始精读')}</span>
              </button>
              {running && total > 0 && (
                <div className={s.deepreadBar} aria-hidden>
                  <i style={{ width: `${Math.round((done / Math.max(total, 1)) * 100)}%` }} />
                </div>
              )}
              {error && <p className={s.deepreadError}>{error}</p>}
              {note && (
                <p className={s.deepreadNote}>
                  {`${tr('已存为精读笔记')}：${note.title}`}
                </p>
              )}
              {preview && <pre className={s.deepreadResult}>{preview}</pre>}
            </>
          )}
        </div>
      )}
    </div>
  )
}
