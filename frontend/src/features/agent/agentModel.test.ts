import { describe, expect, it } from 'vitest'
import {
  activeKernelJobId,
  compactValue,
  coreProfileLines,
  feedbackNotes,
  kernelActionExecution,
  kernelActions,
  kernelUsesRulesFallback,
  parseEvidence,
  percent,
} from './agentModel'

describe('feedbackNotes', () => {
  it('appends the reason label to negative feedback', () => {
    expect(feedbackNotes('helpful')).toBe('用户认为该建议有帮助')
    expect(feedbackNotes('later', 'too_long')).toBe('用户选择稍后再处理该建议：太长')
  })
})

describe('kernel job readers', () => {
  const job = {
    id: 'job-1',
    agent: 'kernel',
    status: 'completed',
    result: {
      status: 'fallback',
      fallback: { source: 'rules' },
      next_actions: [{ id: 'a', title: '复习' }, { id: 1, title: 'bad' }, null],
      action_executions: { a: { status: 'created' } },
    },
  }

  it('reads only well-formed actions', () => {
    expect(kernelActions(job).map(a => a.id)).toEqual(['a'])
    expect(kernelActions({ result: null })).toEqual([])
  })

  it('detects the rules fallback and executions', () => {
    expect(kernelUsesRulesFallback(job)).toBe(true)
    expect(kernelUsesRulesFallback({ result: { status: 'completed' } })).toBe(false)
    expect(kernelActionExecution(job, 'a')).toEqual({ status: 'created' })
    expect(kernelActionExecution(job, 'b')).toBeNull()
  })

  it('finds the active kernel job in the runtime queue', () => {
    const runtime = {
      status: 'running' as const,
      agents: [],
      execution_logs: [],
      task_queue: [
        { id: 'x', agent: 'review', status: 'running' },
        { id: 'y', agent: 'kernel', status: 'completed' },
        { id: 'z', agent: 'kernel', status: 'cancelling' },
      ],
    }
    expect(activeKernelJobId(runtime)).toBe('z')
    expect(activeKernelJobId(null)).toBeNull()
  })
})

describe('evidence parsing', () => {
  it('flattens nested values', () => {
    expect(compactValue({ a: 1, b: null, c: ['x', 'y'] })).toBe('a: 1，c: x；y')
  })

  it('accepts arrays, JSON strings and plain sentences', () => {
    expect(parseEvidence(['a', 'b'])).toEqual(['a', 'b'])
    expect(parseEvidence('["x", {"k": 2}]')).toEqual(['x', 'k: 2'])
    expect(parseEvidence('{"streak": 3}')).toEqual(['streak: 3'])
    expect(parseEvidence('连续 3 天在晚上学习')).toEqual(['连续 3 天在晚上学习'])
    expect(parseEvidence('  ')).toEqual([])
    expect(parseEvidence(null)).toEqual([])
  })
})

describe('coreProfileLines', () => {
  it('reads grouped summaries', () => {
    const profile = { memory_value: JSON.stringify({ summary: [{ category: 'goal', items: ['考研数学', '每天 2 小时'] }] }) }
    expect(coreProfileLines(profile)).toEqual(['goal: 考研数学', 'goal: 每天 2 小时'])
  })

  it('falls back to object entries and plain lines', () => {
    expect(coreProfileLines({ memory_value: '{"style":"visual","summary":[]}' })).toEqual(['style: visual'])
    expect(coreProfileLines({ memory_value: '偏好早晨\n\n喜欢例题' })).toEqual(['偏好早晨', '喜欢例题'])
    expect(coreProfileLines(null)).toEqual([])
  })
})

describe('percent', () => {
  it('formats ratios', () => {
    expect(percent(0.456)).toBe('46%')
    expect(percent(null)).toBe('—')
  })
})
