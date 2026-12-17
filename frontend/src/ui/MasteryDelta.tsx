import { parseServerTime } from '../lib/dates'
import type { ReactNode } from 'react'
import { getLocale } from '../i18n'
import s from './masteryDelta.module.css'

export interface MasteryDeltaProps {
  label: string
  before?: number | null
  after?: number | null
  modelVersion?: string | null
  reason?: string | null
  scope?: 'chapter' | 'concept'
  coverage?: number | null
  confidence?: number | null
  observedConcepts?: number | null
  totalConcepts?: number | null
  source?: string | null
  observedAt?: string | null
  fallback?: ReactNode
}

/** Numeric changes are supplied by one server model; missing/uncertain estimates stay hidden. */
export function MasteryDelta({ label, before, after, modelVersion, reason, scope = 'chapter',
  coverage, confidence, observedConcepts, totalConcepts, source, observedAt, fallback = null }: MasteryDeltaProps) {
  const validNumber = (value: number | null | undefined): value is number =>
    typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100
  const validChapter = scope !== 'chapter' || (typeof coverage === 'number' && coverage > 0
    && typeof confidence === 'number' && confidence > 0)
  if (!validNumber(before) || !validNumber(after) || !modelVersion || reason || !validChapter) {
    return fallback ? <p className={s.fallback} data-mastery-reason={reason ?? 'estimate_unavailable'}>{fallback}</p> : null
  }
  const en = getLocale() === 'en-US'
  const dirKey = after > before ? 'up' : after < before ? 'down' : 'flat'
  const direction = dirKey === 'up' ? (en ? 'increased' : '上升') : dirKey === 'down' ? (en ? 'decreased' : '下降') : (en ? 'unchanged' : '持平')
  const date = parseServerTime(observedAt)
  return <div className={s.strip} role="status" aria-label={`${label} ${Math.round(before)}% → ${Math.round(after)}% · ${direction}`}>
    <div className={s.headline}>
      <strong>{label} {Math.round(before)}% → {Math.round(after)}%</strong>
      <span className={s.dir} data-dir={dirKey}> · {direction}</span>
    </div>
    <div className={s.meta}>
      {scope === 'chapter' && observedConcepts != null && totalConcepts != null && <span>{en ? `${observedConcepts}/${totalConcepts} concepts checked` : `已验证 ${observedConcepts}/${totalConcepts} 个知识点`} · </span>}
      {confidence != null && <span>{en ? 'Confidence' : '可信度'} {Math.round(confidence * 100)}% · </span>}
      {source && <span>{source}</span>}
      {date && !Number.isNaN(date.getTime()) && <span> · {date.toLocaleString(en ? 'en-US' : 'zh-CN')}</span>}
    </div>
  </div>
}
