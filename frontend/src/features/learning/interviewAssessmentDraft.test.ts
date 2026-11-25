import { beforeEach, afterEach, expect, it } from 'vitest'
import { setApiSessionUser } from '../../services/sessionScope'
import { getInterviewQuestionForNode, INTERVIEW_QUESTIONS } from '../roadmap/interviewQuestionBank'
import {
  EMPTY_INTERVIEW_DRAFT, buildInterviewAssessmentInput, clearInterviewCheckDraft,
  isInterviewResult, readInterviewCheckDraft, saveInterviewCheckDraft,
} from './interviewAssessmentDraft'

beforeEach(() => { localStorage.clear(); setApiSessionUser(31) })
afterEach(() => setApiSessionUser(null))

it('persists only within the current user and task and restores the two-stage drill', () => {
  const value = {primary:'主问题独立解释',followup:'追问中的反例',showFollowup:true,hintUsed:false}
  expect(saveInterviewCheckDraft(20, value)).toBe(true)
  expect(readInterviewCheckDraft(20)).toEqual(value)
  expect(readInterviewCheckDraft(21)).toBeNull()
  setApiSessionUser(32)
  expect(readInterviewCheckDraft(20)).toBeNull()
  setApiSessionUser(31)
  clearInterviewCheckDraft(20)
  expect(readInterviewCheckDraft(20)).toBeNull()
})

it('only generates an evaluated oral response after both questions are answered, never completing the task', () => {
  const question = getInterviewQuestionForNode('v2_R04')!
  expect(() => buildInterviewAssessmentInput(question, EMPTY_INTERVIEW_DRAFT)).toThrow()
  expect(() => buildInterviewAssessmentInput(question, {
    primary:'回答',followup:'',showFollowup:true,hintUsed:false,
  })).toThrow()
  const input = buildInterviewAssessmentInput(question, {
    primary:'RRF融合排序',followup:'需要重排模型',showFollowup:true,hintUsed:false,
  })
  expect(input.mark_task_completed).toBe(false)
  expect(input.output_text).toContain('主问题')
  expect(input.output_text).toContain('情景追问')
  expect(input.rubric).toContain('无代码、独立测试及复测证据')
  expect(isInterviewResult(input.rubric)).toBe(true)
  expect(isInterviewResult('准确性、结构清晰')).toBe(false)
})

it('all thirty route questions fit the existing output evaluation service limits', () => {
  for (const question of INTERVIEW_QUESTIONS) {
    const payload = buildInterviewAssessmentInput(question, {
      primary:'独立回答：概念、机制与取舍', followup:'尝试解释异常分支和项目迁移',showFollowup:true,hintUsed:false,
    })
    expect(payload.rubric!.length).toBeLessThanOrEqual(1000)
    expect(payload.output_text.length).toBeLessThanOrEqual(5000)
  }
})

it('records hint usage as a non-independent attempt', () => {
  const input = buildInterviewAssessmentInput(getInterviewQuestionForNode('A01')!, {
    primary:'一种是不合法的值', followup:'先捕获异常再区分',showFollowup:true,hintUsed:true,
  })
  expect(input.rubric).toContain('只能算引导练习')
  expect(input.output_text).toContain('本人声明使用过提示')
})
