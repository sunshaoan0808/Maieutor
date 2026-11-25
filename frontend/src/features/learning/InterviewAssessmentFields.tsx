import { Button, Field, Textarea } from '../../ui'
import type { InterviewQuestion } from '../roadmap/interviewQuestionBank'
import type { InterviewCheckDraft } from './interviewAssessmentDraft'
import s from './interviewCheck.module.css'

export function InterviewAssessmentFields({
  question, draft, onChange, disabled,
}: {
  question: InterviewQuestion
  draft: InterviewCheckDraft
  onChange: (value: InterviewCheckDraft) => void
  disabled: boolean
}) {
  return (
    <section className={s.check} aria-label="面试式知识检测">
      <p className={s.intro}>
        用面试题检验这节知识是否真的理解：先独立解释，再回答情景追问。
        本次评估只记录口头回答质量，不能代替代码实操与隔日复测。
      </p>
      <div className={s.question}>
        <span className={s.step}>01 · 核心解释</span>
        <p>{question.question}</p>
      </div>
      <Field label="我的独立回答" htmlFor="interview-primary-answer">
        <Textarea id="interview-primary-answer" reading rows={4} autoGrow maxHeight={240} maxLength={1800}
          value={draft.primary} disabled={disabled}
          placeholder="先用自己的话回答。请讲清原因、机制，必要时结合自己的项目。"
          onChange={e => onChange({ ...draft, primary: e.target.value })}/>
      </Field>
      {!draft.showFollowup ? (
        <Button size="sm" variant="secondary" disabled={disabled || !draft.primary.trim()}
          onClick={() => onChange({ ...draft, showFollowup: true })}>
          已答主问题，查看情景追问
        </Button>
      ) : (
        <>
          <div className={s.question}>
            <span className={s.step}>02 · 变化场景 / 追问</span>
            <p>{question.followUp}</p>
          </div>
          <Field label="我的独立追问回答" htmlFor="interview-followup-answer">
            <Textarea id="interview-followup-answer" reading rows={4} autoGrow maxHeight={240} maxLength={1800}
              value={draft.followup} disabled={disabled}
              placeholder="不仅说结论，还要解释为什么这么处理、有哪些失败边界。"
              onChange={e => onChange({ ...draft, followup: e.target.value })}/>
          </Field>
          <label className={s.hints}>
            <input type="checkbox" checked={draft.hintUsed} disabled={disabled}
              onChange={e => onChange({ ...draft, hintUsed: e.target.checked })}/>
            <span>这轮回答中，我看过提示、参考答案或借助 AI。这样的回答应记录为引导练习，不算无提示通过。</span>
          </label>
        </>
      )}
      <p className={s.footer}>AI 评分用于定位知识缺口；没有工程证据时，节点不会因此自动标记为 L3 掌握。</p>
    </section>
  )
}
