import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { H5PPlayer } from './H5PPlayer'

let root: Root
let host: HTMLDivElement

async function settle() {
  for (let i = 0; i < 6; i++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 0))
    })
  }
}

async function renderPlayer(content: Record<string, unknown>) {
  await act(async () => {
    root.render(<H5PPlayer content={content} />)
  })
  await settle()
}

function findButton(text: string): HTMLButtonElement {
  const btn = [...host.querySelectorAll('button')].find(
    b => b.textContent?.replace(/\s+/g, '') === text.replace(/\s+/g, ''),
  )
  if (!btn) {
    throw new Error(
      `Button "${text}" not found. Buttons: ${[...host.querySelectorAll('button')]
        .map(b => b.textContent)
        .join(' | ')}`,
    )
  }
  return btn as HTMLButtonElement
}

function findButtonContaining(text: string): HTMLButtonElement {
  const btn = [...host.querySelectorAll('button')].find(b => b.textContent?.includes(text))
  if (!btn) {
    throw new Error(`Button containing "${text}" not found`)
  }
  return btn as HTMLButtonElement
}

async function clickButton(text: string) {
  const btn = findButton(text)
  await act(async () => {
    btn.click()
  })
  await settle()
}

async function clickContaining(text: string) {
  const btn = findButtonContaining(text)
  await act(async () => {
    btn.click()
  })
  await settle()
}

function inputs(): HTMLInputElement[] {
  return [...host.querySelectorAll('input[type="text"]')] as HTMLInputElement[]
}

async function setInputValue(index: number, value: string) {
  const input = inputs()[index]
  if (!input) throw new Error(`Input ${index} not found`)
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await settle()
}

function questionSet() {
  return {
    intro: '欢迎来到测验',
    progressText: '第 @current 题 / 共 @total 题',
    passPercent: 60,
    overallFeedback: [
      { from: 0, to: 49, feedback: '继续努力' },
      { from: 50, to: 100, feedback: '做得很好' },
    ],
    questions: [
      {
        library: 'H5P.TrueFalse 1.8',
        params: {
          statement: '太阳从东边升起',
          correct: true,
          behaviour: {
            enableRetry: true,
            enableSolutionsButton: true,
            feedbackOnCorrect: '正确！太阳确实从东边升起。',
            feedbackOnWrong: '不对哦，太阳从东边升起。',
          },
          l10n: { true: '正确', false: '错误' },
        },
      },
      {
        library: 'H5P.MultiChoice 1.16',
        params: {
          question: '以下哪个是行星？',
          answers: [
            {
              text: '地球',
              correct: true,
              tipsAndFeedback: { chosenFeedback: '地球是行星', notChosenFeedback: '地球是行星' },
            },
            {
              text: '太阳',
              correct: false,
              tipsAndFeedback: { chosenFeedback: '太阳是恒星', notChosenFeedback: '太阳是恒星' },
            },
            {
              text: '月亮',
              correct: false,
              tipsAndFeedback: { chosenFeedback: '月亮是卫星', notChosenFeedback: '月亮是卫星' },
            },
          ],
          UI: { checkAnswerButton: '检查', showSolutionButton: '查看答案', tryAgainButton: '重试' },
          l10n: { correct: '正确', incorrect: '错误' },
        },
      },
      {
        library: 'H5P.Blanks 1.14',
        params: {
          text: '法国首都是 *Paris*。',
          questions: ['*Paris*'],
          behaviour: { enableRetry: true, enableSolutionsButton: true },
          l10n: {
            checkAnswer: '检查',
            showSolution: '查看答案',
            tryAgain: '重试',
            correctText: '正确',
            incorrectText: '错误',
          },
        },
      },
    ],
  } as Record<string, unknown>
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

describe('H5PPlayer', () => {
  it('QuestionSet: 渲染进度与第 1 题', async () => {
    await renderPlayer(questionSet())
    expect(host.textContent).toContain('第 1 题 / 共 3 题')
    expect(host.textContent).toContain('太阳从东边升起')
    expect(host.textContent).toContain('欢迎来到测验')
    expect(host.querySelector('button[aria-pressed="true"]')).toBeNull()
  })

  it('TrueFalse: 选对 → 正确反馈 → 下一题进入多选题', async () => {
    await renderPlayer(questionSet())
    await clickButton('正确')
    expect(host.textContent).toContain('正确！太阳确实从东边升起。')
    await clickContaining('下一题')
    expect(host.textContent).toContain('第 2 题 / 共 3 题')
    expect(host.textContent).toContain('以下哪个是行星？')
  })

  it('TrueFalse: 选错 → 错误反馈 + 查看答案', async () => {
    await renderPlayer(questionSet())
    await clickButton('错误')
    expect(host.textContent).toContain('不对哦，太阳从东边升起。')
    expect(host.textContent).toContain('查看答案')
    expect(host.textContent).toContain('重试')
    await clickButton('查看答案')
    expect(host.textContent).toContain('正确答案：正确')
  })

  it('MultiChoice: 单选正确 → 反馈 + 下一题', async () => {
    await renderPlayer(questionSet())
    await clickButton('正确')
    await clickContaining('下一题')
    await clickContaining('地球')
    await clickButton('检查')
    expect(host.textContent).toContain('地球是行星')
    expect(host.textContent).toContain('下一题')
  })

  it('MultiChoice: 选错 → 错误反馈 + 重试', async () => {
    await renderPlayer(questionSet())
    await clickButton('正确')
    await clickContaining('下一题')
    await clickContaining('太阳')
    await clickButton('检查')
    expect(host.textContent).toContain('太阳是恒星')
    expect(host.textContent).toContain('重试')
    await clickButton('重试')
    expect(host.querySelector('input[type="text"]')).toBeNull()
    expect(host.textContent).toContain('以下哪个是行星？')
  })

  it('Blanks: 输入 paris（小写）判对；结果页 100% 并可重做', async () => {
    await renderPlayer(questionSet())
    await clickButton('正确')
    await clickContaining('下一题')
    await clickContaining('地球')
    await clickButton('检查')
    await clickContaining('下一题')
    expect(host.textContent).toContain('法国首都是')

    await setInputValue(0, 'paris')
    await clickButton('检查')
    expect(host.textContent).toContain('全部正确')

    await clickContaining('查看结果')
    expect(host.textContent).toContain('100%')
    expect(host.textContent).toContain('答对 3 / 3 题')
    expect(host.textContent).toContain('做得很好')
    expect(host.textContent).toContain('通过')

    await clickButton('重做全部')
    expect(host.textContent).toContain('第 1 题 / 共 3 题')
    expect(host.textContent).toContain('太阳从东边升起')
  })

  it('Blanks: 查看答案填入正确答案', async () => {
    const content = {
      library: 'H5P.Blanks 1.14',
      params: {
        text: '法国首都是 *Paris*。',
        behaviour: { enableRetry: true, enableSolutionsButton: true },
      },
    }
    await renderPlayer(content)
    await clickButton('查看答案')
    expect(inputs()[0]?.value).toBe('Paris')
  })

  it('Blanks: 多个空且支持多种可接受答案（/ 与 :: 分隔）', async () => {
    const content = {
      library: 'H5P.Blanks 1.14',
      params: {
        text: '颜色是 *red/blue* 和 *green::yellow*。',
        behaviour: { enableRetry: true, enableSolutionsButton: true },
      },
    }
    await renderPlayer(content)
    expect(inputs().length).toBe(2)
    await setInputValue(0, 'blue')
    await setInputValue(1, 'yellow')
    await clickButton('检查')
    expect(host.textContent).toContain('全部正确')
  })

  it('单题模式：直接渲染单个 TrueFalse，无进度条', async () => {
    const content = {
      library: 'H5P.TrueFalse 1.8',
      params: {
        statement: '单题测试',
        correct: false,
        behaviour: { enableRetry: true, enableSolutionsButton: true },
        l10n: { true: '是', false: '否' },
      },
    }
    await renderPlayer(content)
    expect(host.textContent).toContain('单题测试')
    expect(host.textContent).toContain('是')
    expect(host.textContent).toContain('否')
    expect(host.textContent).not.toContain('第 1')
  })

  it('直接 params 对象（上传的 .h5p 包 content.json）也能渲染', async () => {
    const content = {
      statement: '上传包测试',
      correct: 'true',
      behaviour: { enableRetry: true, enableSolutionsButton: true },
    }
    await renderPlayer(content)
    expect(host.textContent).toContain('上传包测试')
    await clickButton('正确')
    expect(host.textContent).toContain('回答正确')
  })

  it('不支持的 library 显示温和提示', async () => {
    await renderPlayer({ library: 'H5P.Unsupported 1.0', params: {} })
    expect(host.textContent).toContain('暂不支持该互动题型')
  })

  it('progressText 缺失时使用默认文案', async () => {
    const content = {
      questions: [{ library: 'H5P.TrueFalse 1.8', params: { statement: '测试', correct: true } }],
    }
    await renderPlayer(content)
    expect(host.textContent).toContain('第 1 / 1 题')
  })

  it('切换 content 时自动重置', async () => {
    const content1 = { library: 'H5P.TrueFalse 1.8', params: { statement: '题目 1', correct: true } }
    const content2 = { library: 'H5P.TrueFalse 1.8', params: { statement: '题目 2', correct: true } }
    await renderPlayer(content1)
    expect(host.textContent).toContain('题目 1')

    await renderPlayer(content2)
    expect(host.textContent).toContain('题目 2')
    expect(host.textContent).not.toContain('题目 1')
  })
})
