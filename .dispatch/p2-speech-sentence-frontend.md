# 任务：朗读当前句高亮（前端切片，CB-P1-3 验收补齐）

仓库：`/root/Maieutor`。只改 `frontend/`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase / merge`；禁止 `docker`。
- 不改既有测试断言，只新增用例；不重构无关代码。
- 必须真跑 `tsc --noEmit`、`eslint`、`vitest` 并把结果贴进报告。

## 现状
- `frontend/src/features/materials/useSpeech.ts`：封装 `speechSynthesis`，目前整段读，**没接 `onboundary`**，所以只能"读全文"，无法高亮当前句。
- 阅读器两处入口：`PdfCanvasViewer.tsx`（PDF 当前页，`pageText(doc, page)` 取文本）、`MaterialReader.tsx`（文本视图，正文容器带 `data-material-prose-body="true"`）。
- i18n：`tr()` / `trf()`，新增文案要同时补 `src/i18n/en-US.json`。

## 任务
### 1. 句子切分工具 `frontend/src/features/materials/speechSentences.ts`
- `splitSentences(text: string): { text: string; start: number; end: number }[]`
- 按中英文句末标点（`。！？!?；;\n`）+ 连续空白切分，保留原字符偏移（`start/end` 指向原串，供 `onboundary.charIndex` 定位）。
- 过滤空句与纯标点句；上限 400 句（超出截断，避免长文档爆内存）。
- 新增 `speechSentences.test.ts`：中文标点、英文标点、换行、偏移正确、空文本、超长截断。

### 2. `useSpeech` 升级
- 新增返回：`currentSentence: string`、`currentIndex: number`。
- `speak(text)` 内部用 `splitSentences` 切句；`utterance.onboundary`（`event.name === 'word'` 或 `charIndex` 存在时）→ 用 `charIndex` 二分查出所在句，更新 `currentSentence/currentIndex`；`charIndex` 缺失时退化为按时间估算（按句长比例，200 字/分钟）。
- 新增 `speakFrom(text, sentenceIndex)`：从句首开读（`SpeechSynthesisUtterance` 文本仍是整段，但用 `onboundary` 校准入参不需要 —— 简化实现：只读该句及之后的文本，供"点句开读"）。
- `stop()` / `onend` / `onerror` / 卸载都要清空 `currentSentence/currentIndex`。
- **不支持的浏览器保持完全静默**（`supported=false` 时所有返回值为空/不动）。

### 3. 阅读器 UI
- PDF 视图（`PdfCanvasViewer.tsx`）：朗读按钮下加一条朗读字幕条（`role="status"`，`aria-live="polite"`），显示 `正在朗读：<当前句>` + 停止按钮；无当前句时显示 `准备朗读本页…`（有 `speaking` 才显示字幕条，未朗读时不占位）。
- 文本视图（`MaterialReader.tsx`）：同样字幕条；并在 `currentSentence` 变化时用 **CSS Custom Highlight API** 高亮正文中的该句：
  - `if (typeof CSS !== 'undefined' && 'highlights' in CSS)` → `TreeWalker` 找 `[data-material-prose-body="true"]` 内包含该句文本的 `Text` 节点，构造 `Range`，`new Highlight(range)` 注册到 `CSS.highlights.set('maieutor-speech', ...)`；停止/卸载时 `CSS.highlights.delete('maieutor-speech')`；
  - 不看 `CSS.highlights` 的环境（jsdom/旧浏览器）**静默跳过**，不得抛错；
  - 命中后 `range.startContainer.parentElement.scrollIntoView({ block: 'center', behavior: 'smooth' })`，但用户 2 秒内手动滚动过就不抢滚动（用 `scroll` 监听 + 时间戳节流）。
- 字幕条样式加到对应 module.css（`pdfViewer.module.css` / 阅读器样式文件），**双主题都要能读**：浅色底用 `rgba(255,255,255,.9)` + 深字，深色底走现有 CSS 变量，不要写死单一底色。
- 移动端 390 宽不横向溢出（字幕条 `overflow-wrap: anywhere`，最大 2 行省略）。

### 4. 测试
- `useSpeech.test.ts` 扩展：模拟 `SpeechSynthesisUtterance` 与 `onboundary` 事件 → 断言 `currentSentence` 命中第二句；`stop()` 后清空；无 `speechSynthesis` 时不抛错、`supported=false`。
- `MaterialReader.test.tsx` 或新 `SpeechBar.test.tsx`：`speaking=true` 时字幕条出现且文案含当前句；`CSS.highlights` 不存在时不报错。

## 交付
- `cd /root/Maieutor/frontend && npx tsc --noEmit -p tsconfig.json`
- `npx eslint src/features/materials --max-warnings 0`
- `npx vitest run src/features/materials`
- 报告：新增/修改文件清单、三个命令的退出码与 passed 数、`CSS.highlights` 的兼容降级怎么写的。
