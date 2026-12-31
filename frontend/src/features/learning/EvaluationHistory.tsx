import { parseServerTime } from '../../lib/dates'
import { FeedbackComparison } from './FeedbackComparison'
import { Button } from '../../ui'
import { getLocale, localeTag, tr, trf } from '../../i18n'
import type { OutputEvalResult } from '../../services/learningApi'

export function EvaluationGrounding({ result }: { result: OutputEvalResult }) {
  const title = result.chapter_title ?? ''
  const message = result.grounding === 'chapter_text'
    ? trf('对照了「{0}」的原文', [title])
    : result.grounding === 'key_points'
      ? trf('对照了「{0}」的要点', [title])
      : result.grounding === 'task_only'
        ? tr('没有对照资料原文，只看表达是否清楚、完整')
        : tr('这次评估没有保存对照范围')
  const materialId = result.source_ref?.material_id
  const chapterId = result.source_ref?.chapter_id
  return <div><p>{message}</p>
    {typeof materialId === 'number' && <a href={`/materials?id=${materialId}${typeof chapterId === 'number' ? '&chapter=' + chapterId : ''}`}>
      {tr('查看对照资料')}
    </a>}
  </div>
}

export function EvaluationHistory({ latest, onRevise }: {
  latest: OutputEvalResult
  onRevise: (answer: string, rubric?: string | null) => void
}) {
  const time = latest.created_at
    ? parseServerTime(latest.created_at)?.toLocaleString(localeTag(), { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) ?? ''
    : ''
  return (
    <details>
      <summary>{latest.score == null
        ? (getLocale() === 'en-US' ? `Last submission: ungraded · ${time}` : `上次提交：未评分 · ${time}`)
        : trf('上次评估：{0} 分 · {1}', [latest.score, time])}</summary>
      {latest.output_text ? <p style={{ whiteSpace: 'pre-wrap' }}>{latest.output_text}</p> : <p>{tr('这次评估没有保存原回答')}</p>}
      {latest.rubric && <p>{trf('评估标准：{0}', [latest.rubric])}</p>}
      {([
        ['做得好的', latest.strengths], ['还缺的', latest.gaps], ['下一步', latest.next_actions],
      ] as const).map(([title, items]) => items.length > 0 && (
        <section key={title}>
          <strong>{tr(title)}</strong>
          <ul>{items.map((item, index) => <li key={index}>{item}</li>)}</ul>
        </section>
      ))}
      {latest.score != null && <EvaluationGrounding result={latest} />}
      <FeedbackComparison value={latest.comparison} />
      {latest.output_text && (
        <Button variant="ghost" onClick={() => onRevise(latest.output_text!, latest.rubric)}>
          在上次的基础上改
        </Button>
      )}
    </details>
  )
}
