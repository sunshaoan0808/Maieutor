/**
 * 把 PDF 抽取出来的"一视觉行一换行"文本重排成可读段落。
 *
 * 抽取器（pypdf）给的是逐行文本：一行 30 来个字，行尾没有标点是常态，
 * 直接按 markdown 渲染会变成一行一断句，读起来很费劲。这里按句末标点
 * 把行拼回段落，并把 `[第 N 页]` 变成小标题、图片引用单独成块。
 */

const PAGE_MARK = /^\[\s*第\s*(\d+)\s*页\s*\]$/;
const IMAGE_LINE = /^!\[[^\]]*\]\([^)]*\)$/;
/** 页码装饰行：·III· / ·12· / 12 / III */
const PAGE_NUMBER_JUNK = /^[·•\s]*(?:[IVXivx]+|\d{1,3})[·•\s]*$/;
/** 句末标点：命中即认为段落可以结束 */
const SENTENCE_END = /[。！？；：…‥”』」）)\]】]$/;
/** 行首缩进（中文全角空格）通常意味着新段落 */
const INDENT_START = /^[\u3000\u00a0]{1,}/;
/** 章节/小节/图表标题：必须独立成段，否则会被拼进上一段 */
const HEADING_LINE = /^(?:第\s*[0-9一二三四五六七八九十百]+\s*[章节篇]|\d+(?:\.\d+){1,3}(?:\s|$)|[图表]\s*\d+\s*[-–—]\s*\d+)/;
/** 页眉：章名后面挂一个孤零零的页码，属于重复噪声（页码已有正式标记） */
const RUNNING_HEADER = /^第\s*[0-9一二三四五六七八九十百]+\s*[章节篇].{0,40}?\s\d{1,3}$/;
function isCjk(ch: string): boolean {
  return /[\u3000-\u9fff\uff00-\uffef]/.test(ch);
}

/** 拼接两行：中文之间不加空格，西文之间补一个空格 */
function joinLines(prev: string, next: string): string {
  if (!prev) return next;
  const a = prev.slice(-1);
  const b = next.charAt(0);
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

export function reflowPdfText(raw: string): string {
  const lines = raw.split(/\r?\n/);
  const blocks: string[] = [];
  let para = '';

  const flush = () => {
    if (para.trim()) blocks.push(para.trim());
    para = '';
  };

  for (const rawLine of lines) {
    const line = squeezeCjkSpaces(rawLine);

    if (!line) {
      flush();
      continue;
    }
    if (PAGE_NUMBER_JUNK.test(line)) continue;
    if (RUNNING_HEADER.test(line)) continue;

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
    if (INDENT_START.test(rawLine)) {
      flush();
      para = line;
      continue;
    }
    if (HEADING_LINE.test(line)) {
      flush();
      blocks.push(line);
      continue;
    }
    if (!para) {
      para = line;
      continue;
    }
    // 上一段落已经收尾 → 另起一块；否则接着拼（PDF 的换行大多是排版换行）
    if (SENTENCE_END.test(para)) {
      flush();
      para = line;
      continue;
    }
    para = joinLines(para, line);
  }
  flush();

  return blocks.join('\n\n');
}
