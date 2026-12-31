import { describe, expect, it } from 'vitest';
import { reflowPdfText } from './pdfText';

/** 造一段「一视觉行一换行」的抽取文本，页眉按真实书的样子重复 */
function book(pages: number, extraHeaderLine = true): string {
  const out: string[] = [];
  for (let p = 1; p <= pages; p += 1) {
    out.push(`[第 ${p} 页]`);
    out.push(`${p * 3 + 5} SMT 核心工艺解析与`);
    if (extraHeaderLine) out.push('案例分析（第 4 版）');
    out.push('在电子制造工程领域，我们经常会提到或听到电子封装技术、 电子组装技术和');
    out.push(`电子装联技术这三个概念，第${p}页的正文内容。`);
  }
  return out.join('\n');
}

describe('reflowPdfText', () => {
  it('跨页重复的书名页眉被丢弃（不硬编码书名）', () => {
    const out = reflowPdfText(book(20));
    expect(out).not.toContain('SMT 核心工艺解析与');
    expect(out).not.toContain('案例分析（第 4 版）');
    expect(out).toContain('电子装联技术这三个概念');
  });

  it('页标不足 3 个时不启用重复行过滤，短文本不被误删', () => {
    const raw = ['[第 1 页]', '重复出现的一句短话', '正文甲。', '重复出现的一句短话'].join('\n');
    expect(reflowPdfText(raw)).toContain('重复出现的一句短话');
  });

  it('中文序号小标题独立成段，不被拼进上一段', () => {
    const raw = [
      '[第 18 页]',
      '1.3 表面组装基本工艺流程',
      '1．再流焊接工艺流程',
      '再流焊接，也称回流焊接，指通过熔化预先印刷在 PCB 焊盘上的焊膏，',
      '实现表面组装元器件焊端或引脚与 PCB 焊盘之间连接的一种软钎焊接工艺。',
      '1）工艺特点',
      '（1）焊料（以焊膏形式）的施加与加热分开进行，焊点大小可控。',
      '2）工艺流程',
      '印刷焊膏→贴片→再流焊接，如图 1-4 所示。',
    ].join('\n');
    const out = reflowPdfText(raw);
    const blocks = out.split('\n\n');
    expect(blocks).toContain('1．再流焊接工艺流程');
    expect(blocks).toContain('1）工艺特点');
    expect(blocks).toContain('2）工艺流程');
    expect(out).not.toMatch(/1．再流焊接工艺流程再流焊接/);
    expect(out).not.toMatch(/1）工艺特点（1）/);
    expect(out).not.toMatch(/2）工艺流程印刷焊膏/);
  });

  it('标题里带空格/英文也能独立成段（如「1．全 SMD 布局设计」）', () => {
    const raw = [
      '[第 30 页]',
      '1．全 SMD 布局设计',
      '随着元器件封装技术的发展，各类元器件基本上可以用表面组装封装；因此，',
    ].join('\n');
    const blocks = reflowPdfText(raw).split('\n\n');
    expect(blocks).toContain('1．全 SMD 布局设计');
  });

  it('正文中以序号开头但不是标题的长行不被切碎', () => {
    const raw = [
      '[第 2 页]',
      '2．这个句子开头带序号但它其实是很长的一段正文，不应该被当成标题单独切出来。',
      '下一句继续。',
    ].join('\n');
    const blocks = reflowPdfText(raw).split('\n\n');
    const body = blocks.find((b) => b.includes('这个句子开头带序号'));
    expect(body).toBeTruthy();
    expect(body).toContain('不应该被当成标题');
  });

  it('单独占一行的「（1）」起新段，不粘到上个小标题后面', () => {
    const raw = [
      '[第 32 页]',
      'PCBA组装方式',
      '（1）',
      '全 SMD 布局设计',
      '随着元器件封装技术的发展，各类元器件基本上可以用表面组装封装；',
    ].join('\n');
    const blocks = reflowPdfText(raw).split('\n\n');
    expect(blocks.some((b) => b === 'PCBA组装方式')).toBe(true);
    const item = blocks.find((b) => b.startsWith('（1）'));
    expect(item).toContain('全 SMD 布局设计');
  });

  it('保留 GFM 表格逐行结构与展示公式块', () => {
    const raw = [
      '[第 13 页]',
      '[表格 1]',
      '| fatigue life cycle (FE model) |  | fatigue life cycle (test) |',
      '| --- | --- | --- |',
      '| 223 245 259 |  | 204 246 288 |',
      '',
      '$$',
      '\\int_0^1 x^2 dx',
      '$$',
    ].join('\n');
    const out = reflowPdfText(raw);
    expect(out).toContain(
      '| fatigue life cycle (FE model) | | fatigue life cycle (test) |\n| --- | --- | --- |\n| 223 245 259 | | 204 246 288 |'
    );
    expect(out).toContain('$$\n\\int_0^1 x^2 dx\n$$');
    expect(out).not.toContain('| --- | --- | --- | | 223');
  });

  it('双倍行距导致每行都有空行时，视觉行仍拼回同一段', () => {
    const fragments = [
      '1. Introduction',
      'Gold (Au), as a surface finish, is used extensively in',
      'high reliability electronics due to excellent',
      'solderability, wire bondability and cost competitiveness,',
      'while brittle intermetallic compounds control the joint strength',
      'and the diffusion of gold into the solder matrix continues',
      'throughout reflow and solid-state aging, which makes the',
      'interface evolution sensitive to the initial gold thickness',
      'and the thermal history of the assembly process.',
    ];
    const raw = ['[第 2 页]', ...fragments].join('\n\n');
    const blocks = reflowPdfText(raw).split('\n\n');
    const intro = blocks.find((block) => block.startsWith('Gold (Au)'));
    expect(intro).toContain('high reliability electronics due to excellent');
    expect(intro).toContain('thermal history of the assembly process.');
    expect(blocks.filter((block) => block.startsWith('Gold (Au)'))).toHaveLength(1);
    expect(blocks).toContain('1. Introduction');
  });

  it('期刊题名、作者、单位独立成块，不被拼成一行', () => {
    const raw = [
      '[第 2 页]',
      '引文格式：',
      '刘克, 洪佑承, 李文杰, 等. 电子元件焊点可靠性寿命预测模型研究进展 [J]. 集成技术, 2026, 15(6): 37-56.',
      '电子元件焊点可靠性寿命预测模型研究进展',
      '刘　克　洪佑承　李文杰　刘志权*',
      '(南方科技大学　半导体学院(国家卓越工程师学院)　深圳　518055)',
      '摘　要　随着电子设备向高功率密度与微型化方向发展，焊点可靠性问题日益凸显。',
      '关键词　焊点可靠性；寿命预测；热疲劳',
      '1 引 言',
      '电子元器件焊点作为微电子封装中的核心互连结构，承担着电气连接、机械支撑与散热等多重功能。',
    ].join('\n');
    const blocks = reflowPdfText(raw).split('\n\n');
    expect(blocks).toContain('电子元件焊点可靠性寿命预测模型研究进展');
    expect(blocks).toContain('刘克　洪佑承　李文杰　刘志权*');
    expect(blocks).toContain('(南方科技大学　半导体学院(国家卓越工程师学院)　深圳　518055)');
    expect(blocks).toContain('1 引言');
    expect(blocks).toContain('关键词　焊点可靠性；寿命预测；热疲劳');
    expect(blocks.join('\n')).not.toContain('研究进展刘克');
    expect(blocks.join('\n')).not.toContain('研究进展刘　克');
  });
});
