import { afterEach, expect, it } from 'vitest'
import enUS from './en-US.json'
import { tr, trf, useLocaleStore } from '.'
import { reviewSummary } from '../features/review/reviewFeedback'
import { ApiRequestError, getApiErrorMessage } from '../services/apiClient'

afterEach(() => {
  useLocaleStore.getState().setLocale('zh-CN')
  localStorage.removeItem('mx_locale')
})

it('preserves every interpolation slot when translating UI feedback', () => {
  const slots = (text: string) => [...new Set(text.match(/\{\d+\}/g) ?? [])].sort()
  for (const [source, translated] of Object.entries(enUS)) {
    expect(slots(translated), source).toEqual(slots(source))
  }
})

it('keeps remembered-with-effort counts and the practice action accurate in English', () => {
  useLocaleStore.getState().setLocale('en-US')
  expect(reviewSummary([3, 5, 1])).toBe('Self-rating: recalled 2 of 3 (1 with effort), missed 1.')
  expect(tr('记录本次练习')).toBe('Record this practice')
  expect(trf('记下了 · 下次：{0}', ['tomorrow'])).toBe('Saved · Next: tomorrow')
})

it('distinguishes partial, empty and malformed card batches in English', () => {
  useLocaleStore.getState().setLocale('en-US')
  expect(trf('补齐剩余 {0} 张', [1])).toBe('Generate remaining cards (1)')
  expect(tr('本次没有新增卡片。AI 未提供有效且不重复的问答。'))
    .toBe('No cards added. The AI returned no new, valid question-and-answer pairs.')
  const malformed = new ApiRequestError('AI 返回的卡片格式有误，请重试。', { status: 502 })
  expect(getApiErrorMessage(malformed, '生成失败'))
    .toBe('The AI returned cards in an invalid format. Please try again.')
})

it('preserves recovery instructions for saved answers and incomplete OCR', () => {
  useLocaleStore.getState().setLocale('en-US')
  expect(trf('已保存 {0} 题，重试只会提交未保存的回答。', [2]))
    .toBe('Answers saved: 2. Retrying will submit only unsaved answers.')
  expect(new ApiRequestError('原答已保存，讲评暂不可用，请稍后重试讲评', { status: 503 }).message)
    .toBe('Your original answer was saved. Feedback is temporarily unavailable. Retry feedback later.')
  expect(new ApiRequestError('资料含未识别页，请先重新识别异常页后再分析', { status: 422 }).message)
    .toBe('Some pages could not be read. Run OCR again on those pages before starting the analysis.')
})

it('keeps evaluation references distinct from unverified chapter mastery and preserves user titles', () => {
  useLocaleStore.getState().setLocale('en-US')
  expect(trf('对照了「{0}」的原文', ['向量学习笔记']))
    .toBe('Checked against the text of "向量学习笔记"')
  expect(tr('没有对照资料原文，只看表达是否清楚、完整'))
    .toBe('Not checked against your material; only clarity and completeness were assessed')
  expect(tr('章节掌握情况仍待更多练习与复习验证'))
    .toBe('More practice and review will help verify chapter mastery')
  expect(tr('章节证据不足，暂不合成总进度'))
    .toBe('There is not enough chapter evidence to calculate overall progress')
})
