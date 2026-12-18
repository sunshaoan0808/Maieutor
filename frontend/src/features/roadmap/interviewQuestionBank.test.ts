import { expect, it } from 'vitest'
import {
  INTERVIEW_QUESTIONS, INTERVIEW_SOURCES,
  buildInterviewPracticePrompt, getInterviewQuestionForNode,
} from './interviewQuestionBank'

const expectedNodes = [
  'A01', 'A02', 'A03', 'A04', 'A05', 'A06',
  'R01', 'R02', 'R03', 'R04', 'R05', 'R06',
  'G01', 'G02', 'G03', 'G04', 'G05', 'G06',
  'D01', 'D02', 'D03', 'D04',
  'E01', 'E02', 'E03', 'E04', 'E05',
  'I01', 'I02', 'I03',
]

it('provides exactly one practice question and one follow-up for every V2 route node', () => {
  expect(INTERVIEW_QUESTIONS).toHaveLength(expectedNodes.length)
  expect(new Set(INTERVIEW_QUESTIONS.map(question => question.id)).size).toBe(expectedNodes.length)
  for (const id of expectedNodes) {
    const question = getInterviewQuestionForNode('v2_' + id)
    expect(question?.nodeId).toBe(id)
    expect(question?.question.length).toBeGreaterThan(12)
    expect(question?.followUp.length).toBeGreaterThan(12)
    expect(question?.focus.length).toBeGreaterThan(12)
    expect(INTERVIEW_SOURCES[question!.source]).toBeDefined()
  }
})

it('never attaches interview questions to another route or a misleading substring', () => {
  expect(getInterviewQuestionForNode('english-grammar')).toBeNull()
  expect(getInterviewQuestionForNode('xv2_A01')).toBeNull()
  expect(getInterviewQuestionForNode('v2_I99')).toBeNull()
  expect(getInterviewQuestionForNode('v2_A01-extra')).toBeNull()
})

it('does not prefill a specific learner’s resume or project', () => {
  for (const item of INTERVIEW_QUESTIONS) {
    const prompt = buildInterviewPracticePrompt('练习', item)
    expect(prompt).not.toMatch(/启问|招投标|标书系统|你简历中/)
    expect(prompt).toContain('假设')
  }
})

it('starts with a single question and makes the grading, provenance and mastery boundaries explicit', () => {
  const question = getInterviewQuestionForNode('v2_A01')!
  const prompt = buildInterviewPracticePrompt('A01 · Python 数据与异常', question)
  expect(prompt).toContain(question.question)
  expect(prompt).toContain(question.followUp)
  expect(prompt).toContain('先只提出第一题')
  expect(prompt).toContain('0～8 分')
  expect(prompt).toContain('不得自动变更路线完成状态')
  expect(prompt).toContain('不能只背标准答案')
})
