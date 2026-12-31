import { describe, expect, it } from 'vitest';
import { parsePdfBlocks } from './pdfBlocks';
import { reflowPdfText } from './pdfText';

const kinds = (content: string) => parsePdfBlocks(content).map(block => block.kind);

describe('parsePdfBlocks', () => {
  it('marks page blocks and inherits the page number to following blocks', () => {
    const content = '[第 3 页]\n1．概述\n正文第一行\n\n[第 4 页]\n继续正文';
    const blocks = parsePdfBlocks(content);
    expect(blocks.map(block => block.kind)).toEqual(['page', 'heading', 'para', 'page', 'para']);
    expect(blocks[0]).toMatchObject({ kind: 'page', text: '[第 3 页]', pageNo: 3 });
    expect(blocks[1]).toMatchObject({ kind: 'heading', text: '1．概述', pageNo: 3, level: 0, numbered: true });
    expect(blocks[2]).toMatchObject({ kind: 'para', text: '正文第一行', pageNo: 3 });
    expect(blocks[3]).toMatchObject({ kind: 'page', text: '[第 4 页]', pageNo: 4 });
    expect(blocks[4]).toMatchObject({ kind: 'para', text: '继续正文', pageNo: 4 });
  });

  it('keeps the original Markdown for standalone figure lines and inherits the page', () => {
    const content = '[第 2 页]\n![](pdf_images/a.jpg)\n![图 1-1](pdf_images/b.jpg)\n正文';
    const blocks = parsePdfBlocks(content);
    expect(blocks.map(block => block.kind)).toEqual(['page', 'figure', 'figure', 'para']);
    expect(blocks[1]).toMatchObject({ kind: 'figure', text: '![](pdf_images/a.jpg)', pageNo: 2 });
    expect(blocks[2]).toMatchObject({ kind: 'figure', text: '![图 1-1](pdf_images/b.jpg)', pageNo: 2 });
  });

  it('maps first, second and deeper numbered headings to levels 0, 1, 2', () => {
    const content = [
      '第一章 总论',
      '一、概述',
      '1．全 SMD 布局设计',
      '1）工艺特点',
      '（1）焊料',
      '1.3.2 更深一节',
      '图 1-1 焊接曲线',
    ].join('\n');
    const blocks = parsePdfBlocks(content);
    expect(blocks.map(block => block.kind)).toEqual(Array(7).fill('heading'));
    expect(blocks.map(block => block.level)).toEqual([0, 0, 0, 1, 1, 2, 2]);
    expect(blocks.every(block => block.numbered)).toBe(true);
  });

  it('does not turn long body lines or punctuated sentences into headings', () => {
    const long = '1．' + '这是一段很长的正文句子用来验证不会被误判成标题'.repeat(2);
    const blocks = parsePdfBlocks(`${long}\n下一句。\n2．这是一句带句号的正文。`);
    expect(blocks).toHaveLength(1);
    expect(blocks[0].kind).toBe('para');
    expect(blocks[0].text).toContain('不会被误判成标题');
    expect(blocks[0].text).toContain('2．这是一句带句号的正文。');
  });

  it('merges consecutive non-empty lines and ends a paragraph on a blank line', () => {
    const content = '第一行\n第二行\n\n第三段';
    const blocks = parsePdfBlocks(content);
    expect(blocks.map(block => block.kind)).toEqual(['para', 'para']);
    expect(blocks[0].text).toBe('第一行\n第二行');
    expect(blocks[1].text).toBe('第三段');
  });

  it('records offsets that point at the start of each block', () => {
    const content = '前言\n\n[第 1 页]\n1．概述\n正文';
    const blocks = parsePdfBlocks(content);
    for (const block of blocks) {
      expect(content.slice(block.offset).startsWith(block.text)).toBe(true);
    }
  });

  it('reads pages and headings from reflowed PDF text', () => {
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
    const blocks = parsePdfBlocks(reflowPdfText(raw));
    expect(blocks[0]).toMatchObject({ kind: 'page', text: '[第 18 页]', pageNo: 18 });
    const headings = blocks.filter(block => block.kind === 'heading');
    expect(headings.map(block => [block.level, block.text])).toEqual([
      [1, '1.3 表面组装基本工艺流程'],
      [0, '1．再流焊接工艺流程'],
      [1, '1）工艺特点'],
      [1, '2）工艺流程'],
    ]);
  });

  it('returns no blocks for empty content', () => {
    expect(parsePdfBlocks('')).toEqual([]);
    expect(kinds('   \n\n  ')).toEqual([]);
  });
});
