import { useState } from 'react'
import { getLocale, tr, trf } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import { importTaskQuestions } from '../../services/outcomeApi'
import { Button } from '../../ui'
import s from '../roadmap/goalOutcome.module.css'

const chineseTemplate = '\ufeff题目,参考答案,选项,知识点\r\n' +
  '"太阳系中离太阳最近的行星是哪一颗？","水星","金星|水星","太阳系"\r\n' +
  '"位于水星与地球之间的行星是？","金星","","太阳系"\r\n'
const englishTemplate = '\ufeffquestion,answer,options,concept\r\n' +
  '"Which planet is closest to the Sun?","Mercury","Mars|Mercury","Solar system"\r\n' +
  '"Which planet lies between Mercury and Earth?","Venus","","Solar system"\r\n'

export function PracticeBankImport({ taskId, empty, onImported }: {
  taskId: number
  empty: boolean
  onImported: (firstId: number) => Promise<void>
}) {
  const [open, setOpen] = useState(empty)
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState('')
  const [error, setError] = useState('')
  async function submit() {
    if (!file || busy) return
    setBusy(true)
    setFeedback('')
    setError('')
    try {
      if (file.size > 128 * 1024) throw Error(tr('每份 CSV 最多 128 KB。'))
      const bytes = await file.arrayBuffer()
      let raw: string
      try { raw = new TextDecoder('utf-8', { fatal: true }).decode(bytes) }
      catch { throw Error(tr('请用 UTF-8 编码保存 CSV 后再试。')) }
      const result = await importTaskQuestions(taskId, raw)
      setFeedback(trf('已加入 {0} 题，跳过 {1} 道重复题。', [result.added, result.duplicates]))
      await onImported(result.first_question_id)
    } catch (cause) {
      setError(getApiErrorMessage(cause, '题库导入失败，请重试。'))
    } finally { setBusy(false) }
  }
  return <details className={s.bank} open={open} onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>{tr('导入自己的题库')}</summary>
    <div className={s.bankBody}>
      <p>{tr('选择带参考答案的 CSV。必填两列是「题目」「参考答案」，可加「选项」「解析」「知识点」。用 | 分隔选项，每次最多 80 题。')}</p>
      <a href={'data:text/csv;charset=utf-8,' + encodeURIComponent(getLocale() === 'zh-CN' ? chineseTemplate : englishTemplate)} download="practice-bank.csv">{tr('下载两题示例 CSV')}</a>
      <p>{tr('题目会加入这个目标的资料。尚未设置验收方式时，将按参考答案核对。')}</p>
      <label className={s.field}>{tr('选择题库 CSV')}
        <input type="file" accept=".csv,text/csv" disabled={busy} onChange={e => {
          setFile(e.target.files?.[0] ?? null)
          setError('')
          setFeedback('')
        }} />
      </label>
      <div><Button size="sm" disabled={!file || busy} onClick={() => void submit()}>{tr('导入本目标题库')}</Button></div>
      {feedback && <p role="status">{feedback}</p>}
      {error && <p role="alert" className={s.error}>{error}</p>}
    </div>
  </details>
}
