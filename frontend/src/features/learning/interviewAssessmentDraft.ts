import { captureApiSession } from '../../services/sessionScope'
import type { OutputEvaluateInput } from '../../services/learningApi'
import type { InterviewQuestion } from '../roadmap/interviewQuestionBank'

export const INTERVIEW_RUBRIC_PREFIX = '[面试式知识检测 v1]'

export interface InterviewCheckDraft {
  primary: string
  followup: string
  showFollowup: boolean
  hintUsed: boolean
}

export const EMPTY_INTERVIEW_DRAFT: InterviewCheckDraft = {
  primary: '', followup: '', showFollowup: false, hintUsed: false,
}

const draftKey = (uid: number | null, taskId: number) => `mnemox.interview-check:${uid}:${taskId}`

export function readInterviewCheckDraft(taskId: number): InterviewCheckDraft | null {
  try {
    const key = draftKey(captureApiSession().userId, taskId)
    const value = JSON.parse(localStorage.getItem(key) || 'null') as Partial<InterviewCheckDraft> | null
    if (!value || typeof value.primary !== 'string' || typeof value.followup !== 'string') return null
    if (value.primary.length > 1800 || value.followup.length > 1800) return null
    return {
      primary: value.primary, followup: value.followup,
      showFollowup: value.showFollowup === true, hintUsed: value.hintUsed === true,
    }
  } catch { return null }
}

export function saveInterviewCheckDraft(taskId: number, value: InterviewCheckDraft): boolean {
  try {
    localStorage.setItem(draftKey(captureApiSession().userId, taskId), JSON.stringify(value))
    return true
  } catch { return false }
}

export function clearInterviewCheckDraft(taskId: number) {
  try { localStorage.removeItem(draftKey(captureApiSession().userId, taskId)) } catch { /* no effect on server attempt */ }
}

export function isInterviewResult(rubric?: string | null): boolean {
  return !!rubric?.startsWith(INTERVIEW_RUBRIC_PREFIX)
}

/** A submitted oral answer is only a practice/evaluation record, never a completed L3 task. */
export function buildInterviewAssessmentInput(
  question: InterviewQuestion, answers: InterviewCheckDraft,
): Pick<OutputEvaluateInput, 'output_text' | 'rubric' | 'mark_task_completed'> {
  const primary = answers.primary.trim()
  const followup = answers.followup.trim()
  if (!primary || !followup || !answers.showFollowup) {
    throw new Error('请先独立回答主问题和追问题')
  }
  if (primary.length > 1800 || followup.length > 1800) {
    throw new Error('回答超过长度上限')
  }
  const rubric = [
    INTERVIEW_RUBRIC_PREFIX,
    '这不是一般作文评分，而是岗位知识验收；按事实正确性、原理因果、方案取舍、异常处理与迁移回答判断。不得因表达流畅就认定理解正确。',
    '主问题：' + question.question,
    '情景追问：' + question.followUp,
    '核心考点：' + question.focus,
    '主问题与追问均需实质回答；任一严重错误或未回答时不得给80分。给出明确错因、关键遗漏、最多两项补学建议。',
    '口头得分不等于工程 L3；无代码、独立测试及复测证据时，不得宣称工程已掌握。',
    answers.hintUsed ? '学习者声明使用了提示/参考答案，本次只能算引导练习，不能作为无提示通过。' : '学习者声明未使用提示，仅记录为自述；未经过独立监考核实。',
  ].join('\n')
  const output_text = [
    '【面试式学习检测】题号：' + question.id,
    '【主问题】' + question.question,
    '【本人回答（主问题）】' + primary,
    '【情景追问】' + question.followUp,
    '【本人回答（追问）】' + followup,
    '【提示使用情况】' + (answers.hintUsed ? '本人声明使用过提示/参考答案' : '本人声明未使用提示'),
  ].join('\n')
  if (rubric.length > 1000 || output_text.length > 5000) {
    throw new Error('题目或答案过长，暂无法提交')
  }
  return { output_text, rubric, mark_task_completed: false }
}
