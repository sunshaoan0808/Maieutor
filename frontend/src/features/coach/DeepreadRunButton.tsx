import { useCallback, useEffect, useRef, useState } from 'react'
import { BookOpen, Loader2, X } from 'lucide-react'

import { tr } from '../../i18n'
import { DEEPREAD_MODES, streamDeepread, type DeepreadMode } from '../../services/deepreadApi'
import s from './sourceReader.module.css'

interface Props {
  materialId: number
  title: string
}

/**
 * 全书精读：三档选择 + 逐段进度。
 * 精读是长任务（一本书十几分钟），所以进度必须可见；结果落 Note，这里只给摘要预览。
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
  const ctrl = useRef<AbortController | null>(null)

  useEffect(() => () => ctrl.current?.abort(), [])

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
            setPreview((event.content ?? '').slice(0, 1200))
          } else if (event.type === 'error') {
            setError(event.message || tr('精读失败'))
          }
        },
      })
    } catch (err) {
      if (!controller.signal.aborted) {
        setError(err instanceof Error ? err.message : tr('精读失败'))
      }
    } finally {
      if (!controller.signal.aborted) setRunning(false)
    }
  }, [materialId, mode])

  const progressText = running
    ? total > 0
      ? `${tr('精读第')} ${done}/${total} ${tr('段…')}`
      : sections > 0
        ? `${tr('已切出')} ${sections} ${tr('段，正在首批调用…')}`
        : tr('正在拆分章节…')
    : ''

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
        </div>
      )}
    </div>
  )
}
