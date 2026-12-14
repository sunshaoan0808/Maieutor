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

/** 页眉/页脚噪声行的归一化：去掉行首页码，压掉空白 */
function normHeaderLine(line: string): string {
  return line.replace(/^\s*\d{1,3}\s+/, '').replace(/\s+/g, ' ').trim();
}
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
  const headerThreshold = Math.max(3, Math.ceil(pageTotal * 0.5));
  const isRepeatedHeader = (line: string): boolean => {
    if (pageTotal < 3) return false;
    const key = normHeaderLine(line);
    if (key.length < 4) return false;
    return (freq.get(key) ?? 0) >= headerThreshold;
  };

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
    if (isRepeatedHeader(line)) continue;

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
    if (HEADING_LINE.test(line) && !(para && BARE_ENUM.test(para))) {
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
