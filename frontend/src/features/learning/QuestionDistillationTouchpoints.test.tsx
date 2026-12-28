import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { QuestionDisputePopover } from './QuestionDisputePopover'
import { QuestionVariantStrip } from './QuestionVariantStrip'
import { QuestionSetCard, readQuestionSets } from '../coach/QuestionSetCard'

const disputeMocks = vi.hoisted(() => ({
  reportQuestionDispute: vi.fn(),
  resolveQuestionDispute: vi.fn(),
}))

vi.mock('../../services/questionDistillationApi', async original => {
  const actual = await original<typeof import('../../services/questionDistillationApi')>()
  return {
    ...actual,
    reportQuestionDispute: (...args: unknown[]) => disputeMocks.reportQuestionDispute(...args),
    resolveQuestionDispute: (...args: unknown[]) => disputeMocks.resolveQuestionDispute(...args),
  }
})

let host: HTMLDivElement
let root: Root

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
  setter?.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
  input.dispatchEvent(new Event('change', { bubbles: true }))
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  disputeMocks.reportQuestionDispute.mockReset()
  disputeMocks.resolveQuestionDispute.mockReset()
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

describe('QuestionVariantStrip', () => {
  it('renders nothing for regular verifiable original questions', async () => {
    await act(async () => {
      root.render(<QuestionVariantStrip isVariant={false} gradingMode="verifiable_key" />)
    })
    expect(host.innerHTML).toBe('')
  })

  it('renders minimal counterfactual badge collapsed by default and toggles diff cleanly', async () => {
    await act(async () => {
      root.render(
        <QuestionVariantStrip
          isVariant
          goal="minimal_counterfactual"
          changedConditions={['将闭区间 [a, b] 改为开区间 (a, b)']}
          keptConditions={['函数 f 在区间内连续']}
          expectedShift="最大值可能不再取到"
        />,
      )
    })

    expect(host.textContent).toContain('最小反例 · 仅改 1 个条件')
    expect(host.textContent).toContain('查看改动条件')
    // Default collapsed: diff details must not clutter the card initially
    expect(host.querySelector('[data-variant-diff="open"]')).toBeNull()
    expect(host.textContent).not.toContain('将闭区间 [a, b] 改为开区间 (a, b)')

    const toggle = [...host.querySelectorAll('button')].find(btn => btn.textContent?.includes('查看改动条件'))
    expect(toggle?.getAttribute('aria-expanded')).toBe('false')

    await act(async () => {
      toggle!.click()
    })

    expect(toggle?.getAttribute('aria-expanded')).toBe('true')
    expect(host.querySelector('[data-variant-diff="open"]')).not.toBeNull()
    expect(host.textContent).toContain('改了什么')
    expect(host.textContent).toContain('将闭区间 [a, b] 改为开区间 (a, b)')
    expect(host.textContent).toContain('保持不变')
    expect(host.textContent).toContain('函数 f 在区间内连续')
    // Anti-spoiler: expectedShift stays hidden before submission unless revealExpectedShift is true
    expect(host.textContent).not.toContain('最大值可能不再取到')

    await act(async () => {
      root.render(
        <QuestionVariantStrip
          isVariant
          goal="minimal_counterfactual"
          changedConditions={['将闭区间 [a, b] 改为开区间 (a, b)']}
          keptConditions={['函数 f 在区间内连续']}
          expectedShift="最大值可能不再取到"
          revealExpectedShift
        />,
      )
    })
    expect(host.textContent).toContain('预期变化')
    expect(host.textContent).toContain('最大值可能不再取到')

    await act(async () => {
      toggle!.click()
    })
    expect(host.querySelector('[data-variant-diff="open"]')).toBeNull()
  })

  it('renders a quiet self-check hint for unkeyed guided_self_check sources', async () => {
    await act(async () => {
      root.render(<QuestionVariantStrip gradingMode="guided_self_check" />)
    })
    expect(host.textContent).toContain('无标准答案 · 引导自查')
    expect(host.textContent).not.toContain('最小反例')
  })
})

describe('QuestionDisputePopover', () => {
  it('submits a dispute with quick reason pill and transitions to disputed state', async () => {
    const onUpdated = vi.fn()
    disputeMocks.reportQuestionDispute.mockResolvedValue({
      status: 'ok',
      question_source_id: 77,
      dispute_state: 'disputed',
      dispute_note: '[garbled_formula] 积分上限乱码',
    })

    await act(async () => {
      root.render(<QuestionDisputePopover sourceId={77} onUpdated={onUpdated} />)
    })

    const trigger = host.querySelector('button')!
    expect(trigger.textContent).toContain('纠错')

    await act(async () => {
      trigger.click()
    })

    const dialog = document.body.querySelector('[role="dialog"]')!
    expect(dialog).not.toBeNull()
    expect(dialog.textContent).toContain('答案有误')
    expect(dialog.textContent).toContain('题干漏字')
    expect(dialog.textContent).toContain('公式乱码')
    expect(dialog.textContent).toContain('解析不严谨')

    const formulaPill = [...dialog.querySelectorAll('button')].find(b => b.textContent?.trim() === '公式乱码')!
    await act(async () => {
      formulaPill.click()
    })

    const noteInput = dialog.querySelector<HTMLInputElement>('input[aria-label="补充说明"]')!
    await act(async () => {
      setInputValue(noteInput, '积分上限乱码')
    })

    const submitBtn = [...dialog.querySelectorAll('button')].find(b => b.textContent?.includes('提交纠错'))!
    await act(async () => {
      submitBtn.click()
    })

    expect(disputeMocks.reportQuestionDispute).toHaveBeenCalledWith(77, {
      reason_code: 'garbled_formula',
      note: '积分上限乱码',
      corrected_answer: null,
    })
    expect(onUpdated).toHaveBeenCalledTimes(1)
    expect(host.textContent).toContain('已标记争议')
  })

  it('resolves an already disputed question via confirm_valid and apply_correction', async () => {
    disputeMocks.resolveQuestionDispute.mockResolvedValue({
      status: 'ok',
      action: 'confirm_valid',
      question_source_id: 78,
      dispute_state: 'resolved_valid',
    })

    await act(async () => {
      root.render(
        <QuestionDisputePopover
          sourceId={78}
          disputeState="disputed"
          disputeNote="[wrong_answer] 原答案疑似印刷错误"
        />,
      )
    })

    expect(host.textContent).toContain('已标记争议')
    await act(async () => {
      host.querySelector('button')!.click()
    })

    const dialog = document.body.querySelector('[role="dialog"]')!
    expect(dialog.textContent).toContain('原答案疑似印刷错误')
    const applyBtn = [...dialog.querySelectorAll('button')].find(b => b.textContent?.trim() === '应用修正') as HTMLButtonElement
    expect(applyBtn.disabled).toBe(true)

    const restoreBtn = [...dialog.querySelectorAll('button')].find(b => b.textContent?.trim() === '恢复正常')!
    await act(async () => {
      restoreBtn.click()
    })

    expect(disputeMocks.resolveQuestionDispute).toHaveBeenCalledWith(78, {
      action: 'confirm_valid',
      corrected_answer: null,
      note: '',
    })
    expect(host.textContent).toContain('纠错')

    // Now test apply_correction flow
    disputeMocks.resolveQuestionDispute.mockResolvedValue({
      status: 'ok',
      action: 'apply_correction',
      question_source_id: 79,
      dispute_state: 'resolved_updated',
    })
    await act(async () => {
      root.render(<QuestionDisputePopover sourceId={79} disputeState="disputed" />)
    })
    await act(async () => {
      host.querySelector('button')!.click()
    })
    const dialog2 = document.body.querySelector('[role="dialog"]')!
    const ansInput = dialog2.querySelector<HTMLInputElement>('input[aria-label="修正答案"]')!
    await act(async () => {
      setInputValue(ansInput, 'x = 2')
    })
    const applyBtn2 = [...dialog2.querySelectorAll('button')].find(b => b.textContent?.trim() === '应用修正') as HTMLButtonElement
    expect(applyBtn2.disabled).toBe(false)
    await act(async () => {
      applyBtn2.click()
    })
    expect(disputeMocks.resolveQuestionDispute).toHaveBeenCalledWith(79, {
      action: 'apply_correction',
      corrected_answer: 'x = 2',
      note: '',
    })
  })
})

describe('QuestionSetCard P0 touchpoints integration', () => {
  it('surfaces variant strip, self-check hint, and dispute trigger on question cards without clutter', async () => {
    vi.stubGlobal('IntersectionObserver', undefined)
    const [block] = readQuestionSets([{
      version: 2,
      action: 'append_to_draft',
      kind: 'question_set',
      title: '反例辨析',
      block_id: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
      questions: [
        {
          id: 1,
          text: '若去掉连续性条件，介值定理还成立吗？',
          format: 'free_text',
          question_source_id: 901,
          is_variant: true,
          changed_conditions: ['去掉闭区间上的连续性'],
          kept_conditions: ['端点函数值异号'],
          grading_mode: 'guided_self_check',
        },
      ],
      source_refs: [],
    }])

    await act(async () => {
      root.render(
        <QuestionSetCard
          block={block}
          userId={1}
          conversationId={5}
          messageId={10}
          onAppend={() => true}
        />,
      )
    })

    expect(host.textContent).toContain('最小反例 · 仅改 1 个条件')
    expect(host.textContent).toContain('无标准答案 · 引导自查')
    expect(host.textContent).toContain('纠错')
    expect(host.textContent).not.toContain('去掉闭区间上的连续性')
  })
})
