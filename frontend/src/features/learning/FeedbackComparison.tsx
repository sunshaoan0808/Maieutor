import { getLocale } from '../../i18n'
import type { FeedbackComparison as Comparison } from '../../services/learningApi'

/** Describes observed answers, never a calibrated mastery increase. */
export function FeedbackComparison({ value }: { value?: Comparison | null }) {
  const en = getLocale() === 'en-US'
  if (!value || value.reason === 'first_attempt') return null
  const messages: Record<string, [string, string]> = {
    same_answer: ['回答与上次相同，这次不算新的独立验证。', 'The answer is unchanged; this is not new independent evidence.'],
    no_reference: ['缺少对照资料，暂不判断知识理解是否改善。', 'Without reference material, understanding cannot be compared.'],
    reference_changed: ['资料或评估标准已变化，这两次结果暂不直接比较。', 'The reference or rubric changed; these attempts are not directly comparable.'],
    evaluator_changed: ['评估模型或方法已变化，这两次结果暂不直接比较。', 'The evaluator changed; these attempts are not directly comparable.'],
    no_shared_concepts: ['两次没有共同验证的知识点，暂不判断变化。', 'No concepts were checked in both attempts; no change is inferred.'],
    practice_mode_changed: ['这次用不同的练习方式验证上次的薄弱点，暂不比较分数。', 'This uses a different practice method to check previous gaps; scores are not compared.'],
  }
  if (!value.comparable) {
    const message = messages[value.reason ?? '']
    return message ? <p role="status">{message[en ? 1 : 0]}</p> : null
  }
  const labels: Record<string, [string, string]> = {
    wrong: ['有错误', 'Incorrect'], partial: ['部分讲清', 'Partial'],
    covered: ['讲清了', 'Explained'], correct: ['答对了', 'Correct'],
  }
  const status = {
    improved: en ? 'Improved this time' : '这次有改善',
    needs_attention: en ? 'Needs another look' : '这次需要再练',
    unchanged: en ? 'Similar performance' : '表现相近',
  }
  return <section aria-label={en ? 'Compared with your previous attempt' : '与上次作答相比'} data-feedback-comparison>
    <strong>{en ? 'Compared with your previous attempt' : '与上次作答相比'}</strong>
    <ul>{value.changes.map(item => <li key={item.concept_id}>
      <strong>{item.name}</strong> · {labels[item.before]?.[en ? 1 : 0] ?? item.before}
      {' → '}{labels[item.after]?.[en ? 1 : 0] ?? item.after} · {status[item.change]}
    </li>)}</ul>
    <p>{en ? 'This compares these answers only. Later practice is still needed to check retention.'
      : '这里只比较两次作答表现，是否长期记住还需要后续复习验证。'}</p>
  </section>
}
