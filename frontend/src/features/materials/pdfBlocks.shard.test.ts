import { describe, expect, it } from 'vitest'

import { parsePdfBlocks } from './pdfBlocks'
import { reflowPdfText } from './pdfText'

/**
 * 摘自材料 9/11 的真实 PDF 文本层（材料 11 第 80 页）：
 * 编号标题后的无编号标题被抽取器硬切成三行，且正文首行没有句末标点。
 */
const RAW = `图 2-6 再流焊接过程中焊膏的状态变化

[第 80 页]
68
SMT 核心工艺解析与
案例分析（第 4 版）
2.2\u2003 焊膏（4）
焊膏的
性能
评价
对一款焊膏进行评价，一般应包括焊膏的使用性能、 助焊剂性能、 金属粉性能三
大部分，详细评价指标如图 2-7 所示。
图 2-7 焊膏评价指标与方法
日常例行检查，主要检测影响工艺质量的五项指标。`

describe('折行标题（无编号）在重排链路里的处理', () => {
  it('reflowPdfText 不把折行标题拼进正文', () => {
    const text = reflowPdfText(RAW)
    expect(text).toContain('焊膏的性能评价')
    const blocks = text.split('\n\n')
    const titleBlock = blocks.find((b) => b.replace(/^#{1,6}\s+/, '').trim() === '焊膏的性能评价')
    expect(titleBlock).toBeTruthy()
    const bodyBlock = blocks.find((b) => b.startsWith('对一款焊膏进行评价'))
    expect(bodyBlock).toBeTruthy()
  })

  it('parsePdfBlocks 把折行标题识别为 heading', () => {
    const blocks = parsePdfBlocks(reflowPdfText(RAW))
    const dump = blocks.map((b) => `${b.kind}:${JSON.stringify(b.text)}`).join('\n')
    // eslint-disable-next-line no-console
    console.log(dump)

    const headingTexts = blocks.filter((b) => b.kind === 'heading').map((b) => b.text)
    expect(headingTexts.some((t) => t.includes('焊膏的性能评价'))).toBe(true)

    for (const block of blocks) {
      if (block.kind !== 'para') continue
      expect(block.text.startsWith('焊膏的')).toBe(false)
      expect(block.text.includes('焊膏的性能评价对一款焊膏')).toBe(false)
    }
  })
})
