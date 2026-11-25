import { useNavigate } from 'react-router-dom'
import { ArrowUpRight, MessageSquareText } from 'lucide-react'
import { Button } from '../../ui'
import {
  buildInterviewPracticePrompt, getInterviewQuestionForNode, INTERVIEW_SOURCES,
} from './interviewQuestionBank'
import s from './interviewPractice.module.css'

interface Props {
  nodeKey: string
  nodeTitle: string
}

/** A read-only, learner-initiated interview drill; no automatic grading or evidence writes. */
export function InterviewPracticePanel({ nodeKey, nodeTitle }: Props) {
  const navigate = useNavigate()
  const question = getInterviewQuestionForNode(nodeKey)
  if (!question) return null

  const source = INTERVIEW_SOURCES[question.source]
  const startPractice = () => {
    const draft = buildInterviewPracticePrompt(nodeTitle, question)
    navigate('/coach?draft=' + encodeURIComponent(draft))
  }

  return (
    <section className={s.panel} aria-label="节点面试练习">
      <div className={s.heading}>
        <div className={s.headingText}>
          <span className={s.kicker}>INTERVIEW CHECK</span>
          <h3>这节知识在面试中怎么问？</h3>
        </div>
        <span className={s.questionId}>{question.id}</span>
      </div>
      <p className={s.question}>{question.question}</p>
      <p className={s.focus}><strong>考察重点：</strong>{question.focus}</p>
      <div className={s.actions}>
        <Button variant="secondary" size="sm" onClick={startPractice}>
          <MessageSquareText size={15} aria-hidden="true" /> 去教练模拟回答
        </Button>
        {source.url ? (
          <a href={source.url} target="_blank" rel="noopener noreferrer" className={s.source}>
            参考面经 <ArrowUpRight size={13} aria-hidden="true" />
          </a>
        ) : (
          <span className={s.source}>按个人知识缺口设计</span>
        )}
      </div>
      <p className={s.note}>先独立回答，再接受追问和错因分析；口头模拟不自动视为工程实操通过。</p>
    </section>
  )
}
