/**
 * 把 PDF 抽取出来的"一视觉行一换行"文本重排成可读段落。
 *
 * 抽取器（pypdf）给的是逐行文本：一行 30 来个字，行尾没有标点是常态，
 * 直接按 markdown 渲染会变成一行一断句，读起来很费劲。这里按句末标点
 * 把行拼回段落，并把 `[第 N 页]` 变成小标题、图片引用单独成块。
 */

import { isPdfTableDelimiter, isPdfTableRow } from './pdfBlocks'

const PAGE_MARK = /^\[\s*第\s*(\d+)\s*页\s*\]$/;
const IMAGE_LINE = /^!\[[^\]]*\]\([^)]*\)$/;
/** 页码装饰行：·III· / ·12· / 12 / III */
const PAGE_NUMBER_JUNK = /^[·•\s]*(?:[IVXivx]+|\d{1,3})[·•\s]*$/;
/** 句末标点：命中即认为段落可以结束 */
const SENTENCE_END = /[。！？；：…‥”』」）)\]\】]$|[.!?]$/;
/** 行首缩进（中文全角空格）通常意味着新段落 */
const INDENT_START = /^[\u3000\u00a0]{1,}/;
/** 章节/小节/图表标题：必须独立成段，否则会被拼进上一段 */
const HEADING_LINE = /^(?:第\s*[0-9一二三四五六七八九十百]+\s*[章节篇]|\d+(?:\.\d+){1,3}\.?(?:\s|$)|\d{1,2}[.)]\s+[A-Z][A-Za-z0-9&/\- ]{2,78}$|[图表]\s*\d+\s*[-–—]\s*\d+)/;
/**
 * 中文书里的手写序号标题：`1．再流焊接工艺流程`、`1）工艺特点`、`一、xxx`、`（3）xxx`。
 * 原文这些是独立标题行，抽取后如果不单列就会被 joinLines 拼成
 * “1．再流焊接工艺流程再流焊接，也称…”，层级全丢。
 * 必须「整行都短、且不以句末标点结尾」才算标题，避免把正文行误切。
 */
const NUM_HEADING = /^(?:\d{1,2}[．.、）)]|[一二三四五六七八九十]{1,3}[、．.]|（\d{1,2}）)\s*[^\s。！？；：][^。！？；：]{0,19}$/;
/** 单独占一行的列表序号：`（1）`、`1）`、`1．` —— 它后面那行才是列表正文 */
const BARE_ENUM = /^(?:（\d{1,2}）|\d{1,2}[）)．.]|[①-⑩]|[一二三四五六七八九十]{1,3}[、．.])$/;
/**
 * 折行标题碎片：PDF 把一行标题硬切成 2–6 字（`焊膏的` / `性能` / `评价`）。
 * 它们没有编号也没有句末标点，必须攒成独立块，否则会被 joinLines 拼进正文。
 */
const isFragment = (line: string): boolean =>
  line.length > 0 &&
  line.length <= 8 &&
  !SENTENCE_END.test(line) &&
  !/[\d０-９]/.test(line) &&
  !BARE_ENUM.test(line)

/** 页眉：章名后面挂一个孤零零的页码，属于重复噪声（页码已有正式标记） */
const RUNNING_HEADER = /^第\s*[0-9一二三四五六七八九十百]+\s*[章节篇].{0,40}?\s\d{1,3}$/;
/** 期刊版式的刊头/卷期行：即使只出现一次也不是正文 */
const JOURNAL_HEADER = /^(?:电子信息|集\s*成\s*技\s*术|\d{1,3}\s*期|第\s*\d+\s*卷|.*(?:Vol\.\s*\d+|JOURNAL OF INTEGRATION TECHNOLOGY).*|20\d{2}\s*年(?:\s*\d{1,2}\s*月)?)$/i;
/** 期刊首页的著录标签：这些行即使没有句末标点也必须从上一段断开 */
const FRONT_LABEL = /^(?:引文格式|摘\s*要|关键词|中图分类号|文献标志码|CSTR|DOI|Abstract|Keywords|Funding|收稿日期|修回日期|基金项目|作者简介|引用格式)(?:\s|[：:])/i;
const FRONT_LABEL_ONLY = /^(?:引文格式|摘\s*要|关键词|中图分类号|文献标志码|CSTR|DOI|Abstract|Keywords|Funding|收稿日期|修回日期|基金项目|作者简介|引用格式)\s*[：:]?\s*$/i;
/** 单独一行的「1 引言」式一级标题（数字和标题之间用空格，而非 1.1） */
const SECTION_HEADING = /^\d{1,2}\s+[\u4e00-\u9fff][^。！？；：]{0,28}$/;

/** 中文作者行：`刘克 洪佑承 李文杰 刘志权*` / `刘　克　洪佑承　...` */
function normalizeCnAuthorLine(raw: string): string | null {
  if (/[，,。；：:]/.test(raw)) return null;
  const parts = raw.trim().split(/[ \t\u3000]+/).filter(Boolean);
  if (parts.length < 2 || parts.length > 10) return null;
  if (!parts.every((part) => /^[\u4e00-\u9fff]{1,6}[*＊]?$/.test(part))) return null;
  if (parts.filter((part) => part.replace(/[*＊]/g, '').length >= 2).length < 2) return null;
  const names: string[] = [];
  for (let i = 0; i < parts.length; i += 1) {
    const current = parts[i];
    const next = parts[i + 1];
    // 两字姓名常被排成「刘　克」；相邻两个单字合成一个姓名
    if (current.replace(/[*＊]/g, '').length === 1 && next && next.replace(/[*＊]/g, '').length === 1) {
      names.push(`${current}${next}`);
      i += 1;
    } else {
      names.push(current);
    }
  }
  return names.join('　');
}

/** 英文作者行：`LIU Ke, HONG Youcheng, ...` / `LIU Ke　HONG Youcheng　...` */
function normalizeEnAuthorLine(raw: string): string | null {
  if (!/[a-z]/.test(raw)) return null;
  const parts = raw.trim().split(/[,\u3000]+/).map((part) => part.trim()).filter(Boolean);
  const nameToken = /^[A-Z][A-Za-z'’\-]*(?:\s+[A-Z][A-Za-z'’\-]*){0,2}\*?$/;
  if (parts.length < 2 || parts.length > 10) return null;
  if (!parts.every((part) => nameToken.test(part))) return null;
  return parts.join(', ');
}

function normalizeAuthorLine(raw: string): string | null {
  return normalizeCnAuthorLine(raw) ?? normalizeEnAuthorLine(raw);
}

/** 作者行上方、没有句末标点的短行：题名（中英文题名可能折成 2–3 行） */
function isTitleCandidate(line: string): boolean {
  if (!line || line.length > 120) return false;
  if (SENTENCE_END.test(line) || /[:：;；,，]|https?:|doi|\[J\]/i.test(line)) return false;
  if (FRONT_LABEL.test(line) || PAGE_MARK.test(line)) return false;
  return true;
}

/** 页眉/页脚噪声行的归一化：去掉行首页码、期号、行尾页码，压掉空白 */
function normHeaderLine(line: string): string {
  return line
    .replace(/^\s*\d{1,3}\s*期?\s*/, '')
    .replace(/\s*\d{1,3}\s*$/, '')
    .replace(/\u3000/g, ' ')
    .replace(/\s+/g, '')
    .trim();
}
function isCjk(ch: string): boolean {
  return /[\u3000-\u9fff\uff00-\uffef]/.test(ch);
}

/** 拼接两行：中文之间不加空格，西文之间补一个空格，断行连字符直接接上 */
function joinLines(prev: string, next: string): string {
  if (!prev) return next;
  const a = prev.slice(-1);
  const b = next.charAt(0);
  if (a === '-' || a === '‐') {
    if (/[A-Za-z0-9]/.test(b)) return prev + next;
  }
  if (isCjk(a) || isCjk(b)) return prev + next;
  return `${prev} ${next}`;
}

/** 折叠中日韩字符之间被抽取器塞进去的多余空格 */
function squeezeCjkSpaces(line: string): string {
  return line
    .replace(/([\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])/g, '$1')
    // 中文标点前不该有空格（抽取器经常在"工艺 ，"这种位置塞一个）
    .replace(/[ \t]+([，。、；：？！）》”’])/g, '$1')
    .replace(/[ \t]{2,}/g, ' ')
    .trim();
}

/** 判断已重排文本块是不是作者行（中英文姓名，多作者以空白/逗号分隔） */
export function isPaperAuthorLine(text: string): boolean {
  return normalizeAuthorLine(text) !== null;
}

/** 判断已重排文本块是不是论文题名（短、无句读、非标签行） */
export function isPaperTitleLine(text: string): boolean {
  return isTitleCandidate(text);
}

function isPDFTableStart(lines: string[], index: number): boolean {
  return (
    index + 1 < lines.length &&
    isPdfTableRow(lines[index]) &&
    isPdfTableDelimiter(lines[index + 1]) &&
    lines[index].includes('|')
  );
}

export function reflowPdfText(raw: string): string {
  const rawLines = raw.split(/\r?\n/);
  const lines = rawLines.map((rawLine) => squeezeCjkSpaces(rawLine));
  const blocks: string[] = [];
  let para = '';

  // 页眉/页脚识别：靠「跨页重复」而不是硬编码书名。
  // 同一行（去掉行首页码后）在过半页面上重复出现，就是版式噪声，正文绝不会这样。
  const pageTotal = lines.filter((l) => PAGE_MARK.test(l.trim())).length;
  const freq = new Map<string, number>();
  if (pageTotal >= 3) {
    for (const l of lines) {
      const key = normHeaderLine(l);
      if (key.length >= 4 && key.length <= 40) freq.set(key, (freq.get(key) ?? 0) + 1);
    }
  }
  const headerThreshold = Math.max(3, Math.ceil(pageTotal * 0.3));
  const isRepeatedHeader = (line: string): boolean => {
    if (pageTotal < 3) return false;
    const key = normHeaderLine(line);
    if (key.length < 4) return false;
    return (freq.get(key) ?? 0) >= headerThreshold;
  };

  // 先找出作者行，再把紧挨在作者上方、没有句末标点的短行当作题名。
  // 题名/作者常被 PDF 抽成一视觉行一段，若不先认出来，joinLines 会把
  // 「题名 + 作者 + 单位」拼成一大坨没有标点的长句。
  const authors = new Map<number, string>();
  rawLines.forEach((rawLine, index) => {
    const author = normalizeAuthorLine(rawLine);
    if (author) authors.set(index, author);
  });
  const titleLines = new Set<number>();
  for (const index of authors.keys()) {
    let cursor = index - 1;
    let count = 0;
    while (cursor >= 0 && count < 3 && !authors.has(cursor) && isTitleCandidate(lines[cursor])) {
      titleLines.add(cursor);
      cursor -= 1;
      count += 1;
    }
  }

  // 旧版抽取器把双倍行距论文的每一视觉行都隔成空行；这种“每行都是段”
  // 的文本不能把空行当段落边界，否则一段会被拆成十几块，AI 提示也跟着每行弹。
  const nonEmptyCount = lines.filter((line) => line.trim().length > 0).length;
  let blankAfterLine = 0;
  for (let i = 0; i + 1 < lines.length; i += 1) {
    if (lines[i].trim().length > 0 && lines[i + 1].trim().length === 0) blankAfterLine += 1;
  }
  const softBlankLines = nonEmptyCount >= 8 && blankAfterLine / nonEmptyCount > 0.45;

  const flush = () => {
    if (para.trim()) blocks.push(para.trim());
    para = '';
  };

  for (let index = 0; index < lines.length; index += 1) {
    const rawLine = rawLines[index];
    const line = lines[index];

    if (!line) {
      if (!softBlankLines) flush();
      continue;
    }
    if (PAGE_NUMBER_JUNK.test(line)) continue;
    if (RUNNING_HEADER.test(line)) continue;
    if (JOURNAL_HEADER.test(line)) continue;
    if (isRepeatedHeader(line)) continue;

    // 展示公式块（$$ ... $$）原样保留，避免 joinLines 把公式与正文黏在一起。
    if (line.trim().startsWith('$$')) {
      flush()
      const mathLines = [line.trim()]
      let cursor = index
      const opensAndClosesOnOneLine = line.trim().length > 2 && line.trim().endsWith('$$')
      if (!opensAndClosesOnOneLine) {
        cursor += 1
        while (cursor < lines.length) {
          mathLines.push(lines[cursor].trim())
          if (lines[cursor].trim().endsWith('$$')) break
          cursor += 1
        }
      }
      blocks.push(mathLines.join('\n'))
      index = cursor
      continue
    }

    // GFM 表格必须保留逐行结构；否则 joinLines 会把表头、分隔行和数据挤成一团。
    if (isPDFTableStart(lines, index)) {
      flush();
      const tableLines = [line, lines[index + 1]]
      let cursor = index + 2;
      while (cursor < lines.length && isPdfTableRow(lines[cursor])) {
        tableLines.push(lines[cursor]);
        cursor += 1;
      }
      blocks.push(tableLines.join('\n'));
      index = cursor - 1;
      continue;
    }

    const pageMark = line.match(PAGE_MARK);
    if (pageMark) {
      flush();
      // 页码做成小标题，既保留定位又能被样式压成一行灰字
      blocks.push(`###### 第 ${pageMark[1]} 页`);
      continue;
    }
    if (IMAGE_LINE.test(line)) {
      flush();
      blocks.push(line);
      continue;
    }
    if (titleLines.has(index)) {
      flush();
      let title = line;
      let cursor = index;
      while (cursor + 1 < lines.length && titleLines.has(cursor + 1)) {
        cursor += 1;
        title = joinLines(title, lines[cursor]);
      }
      blocks.push(title.trim());
      index = cursor;
      continue;
    }
    const author = authors.get(index);
    if (author) {
      flush();
      blocks.push(author);
      continue;
    }
    if (FRONT_LABEL_ONLY.test(line)) {
      flush();
      blocks.push(line);
      continue;
    }
    if (FRONT_LABEL.test(line)) {
      flush();
      para = line;
      continue;
    }
    if (INDENT_START.test(rawLine)) {
      flush();
      para = line;
      continue;
    }
    if ((HEADING_LINE.test(line) || SECTION_HEADING.test(line)) && !(para && BARE_ENUM.test(para))) {
      flush();
      blocks.push(line);
      continue;
    }
    // 中文序号标题（1．xxx / 1）xxx / 一、xxx / （3）xxx）：独立成段，不拼进上一段
    if (NUM_HEADING.test(line) && !SENTENCE_END.test(line) && !(para && BARE_ENUM.test(para))) {
      flush();
      blocks.push(line);
      continue;
    }
    // 光秃秃的列表序号（原文里序号单独占一行）→ 起一个新段，让后文挂在它下面
    if (BARE_ENUM.test(line)) {
      flush();
      para = line;
      continue;
    }
    if (!para) {
      para = line;
      continue;
    }
    // 上一段还是碎片、这一行已是正文 → 碎片是被折行的无编号标题，独立成块
    if (isFragment(para) && !isFragment(line)) {
      blocks.push(`###### ${para.trim()}`);
      para = line;
      continue;
    }
    // 上一段落已经收尾 → 另起一块；否则接着拼（PDF 的换行大多是排版换行）
    if (SENTENCE_END.test(para) && !BARE_ENUM.test(para)) {
      flush();
      para = line;
      continue;
    }
    para = joinLines(para, line);
  }
  flush();

  return blocks.join('\n\n');
}
