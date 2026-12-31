# leeef-reader 吸收评估（2026-12-13）

对象：https://github.com/tianma-if/leeef-reader（AGPL-3.0，Tauri 2 + React 19 + foliate-js，205 个 ts/tsx、约 5.5 万行）
目的：在不破坏 Maieutor（MIT）许可与现有架构的前提下，把它的阅读体验吃进来。

## 结论先说

1. **leeef 本体不能搬**。它 AGPL-3.0，Maieutor 是 MIT。把它的代码并进来，Maieutor 整体就要按 AGPL 开源，且用户通过网络使用时会触发"提供源码"义务。这条路直接封死，不用讨论。
2. **能白拿的是它内嵌的 foliate-js**（`apps/reader/public/vendor/foliate-js`，MIT，John Factotum，上游 johnfactotum/foliate-js，pin 在 commit `78914aef`）。EPUB / MOBI / AZW3 / FB2 / PDF 分页、PDF 重排、PDF 自动裁边、搜索、TTS、金句卡（`quote-image.js`）全在这个包里，24 个 js、440KB、纯 ESM、无 node 内建依赖。leeef 自己的 5.5 万行里，阅读引擎部分其实是"调 foliate"，它的价值在交互设计与产品化。
3. **Maieutor 已经有的，不要重复造**：PDF「原版 / 重排文本」双模式（`PdfCanvasViewer` + `pdfBlocks.ts`）、划词问教练（`LessonPage` 气泡）、朗读（`useSpeech`）、批注与阅读锚点（`ReaderMarksPanel` / `readingAnchor`）、对外 MCP server（`backend/app/mcp/server.py`，553 行 + OAuth）。
4. **真缺口只有 5 个**，按收益排序：EPUB 类电子书阅读（现在 `.epub` 只是被 `_extract_epub` 抽成纯文本，排版/图全丢）→ PDF 自动裁白边（前后端都没有）→ 书摘金句卡（无）→ 阅读时长/连续天数（只有学习统计，无阅读维度）→ MCP 教材域工具（现有工具全是 learning 域，没有 materials/excerpt 域）。

## 实测记录（不是看 README 得出的）

把 vendored `foliate-js` 的 24 个 js 直接拷出来，用 Maieutor 自己的 Vite 8 / rolldown 打包，**失败**，原因三条，都是 leeef 改过 vendored 文件的证据：

```
[plugin builtin:vite-import-glob] Invalid glob pattern: `vendor/pdfjs/*` in 'vendor/pdf.js'
[UNRESOLVED_IMPORT] Could not resolve './vendor/zip.js' in vendor/view.js:32
[UNRESOLVED_IMPORT] Could not resolve './vendor/fflate.js' in vendor/view.js:113
```

- `view.js` 被改成 `await import('./vendor/zip.js')`、`'./vendor/fflate.js'`；
- `pdf.js` 被改成 `new URL('vendor/pdfjs/…', import.meta.url)`，且 `public/vendor/foliate-js/vendor/` 里只有 `fflate.js` / `zip.js`，`pdfjs/` 目录是 `scripts/sync-pdfjs.mjs` 在构建时从 `node_modules/pdfjs-dist` 复制进去的（`pdf.mjs` / `pdf.worker.mjs` / `text_layer_builder.css` / `annotation_layer_builder.css`）。

**所以正确吃法是拿上游 MIT 版，不是搬 leeef 的 vendored 改版**：上游 foliate-js 的动态 import 是可选分支（打不开的格式才 import），pdfjs 通过 `globalThis.pdfjsLib` 注入。Maieutor 已有 `pdfjs-dist ^4.10.38`，正好能喂它；EPUB 解压需要补 `fflate`（MIT，约 30KB）；进 Vite 时把 `view.js` 作为独立 chunk 懒加载，别塞进主 bundle。

## 组件决策表

| leeef 组件 | 体量 | 决策 | 理由 |
|---|---|---:|---|
| foliate-js（EPUB/MOBI/FB2/PDF 分页、重排、crop、search、TTS、quote-image） | 440KB / 24 文件 | **调用**（走上游 MIT 版） | 许可干净，能力完整，Maieutor 完全空缺（EPUB）或半缺（PDF 裁边、金句卡） |
| React UI 层（ReaderView 1956 行、ReaderFooter 1147、LibraryScreen 3329…） | 5.5 万行 | **不搬，只借设计** | AGPL + Tailwind v4/shadcn 栈，Maieutor 是 Radix + CSS Modules，搬了等于重写还染毒 |
| PDF「重排 / 原版」切换 | — | **舍弃** | Maieutor 已有等价物（`pdfBlocks` 块级重排 + `PdfCanvasViewer` 原版），且块级更适合教材（图注、页码、划词锚点） |
| 划词 AI（SelectionPopup → selectionAgent） | 11 文件 | **舍弃** | Maieutor 的 `LessonPage` 划词气泡 + coach 侧线程已覆盖，且接的是自家 prompt 体系 |
| TTS（useReaderTts 880 行 + ReaderTtsBar） | 880 行 | **暂弃** | `useSpeech` 已有；等 EPUB 落地后再看是否需要更细的句级高亮同步 |
| S3/WebDAV 端到端加密同步、可信设备配对 | — | **舍弃** | Maieutor 有自己后端与 `sync/adapters`，两套同步并存必炸 |
| EdgeEver 笔记同步 | — | **舍弃** | 第三方外部服务，与 Maieutor 的课时体系无关 |
| MCP 工具集设计（list_books / search_books / create_excerpt / update_reading_progress） | tools.ts | **借鉴设计，自家实现** | Maieutor 的 `mcp/server.py` 只暴露 learning 域，教材/书摘域是空的；工具命名与语义可直接照学 |
| 金句卡（QuoteShareDialog：paper/forest/night 三主题、SVG 二分自适应字号） | 10 文件 | **重写**（约 150 行 DOM + `toBlob`） | 设计值得抄，代码是 AGPL；foliate 的 `quote-image.js` 是 MIT，可作底层 |
| 阅读统计（readingDays 982 行、时长/连续天数/时段） | 982 行 | **重写** | 逻辑简单（按天聚合 + 断签判定），服务端建表更符合 Maieutor 现状 |

## 分阶段落地（每阶段都有可测验收）

**P0 · EPUB 阅读（最高优先，1–2 天）**
- 前端 `features/materials/EpubReader.tsx`：懒加载上游 foliate-js `<foliate-view>`，喂后端原文件（`materialFileUrl`），方向键/滑动翻页、目录侧栏、进度写回 `readerStateApi`。
- 验收：3 本真实 EPUB（含图文混排、中文竖排可选）打开成功率 100%；翻页 60fps 无白屏；进度刷新后复现到同一 CFI 位置。

**P1 · PDF 自动裁白边（0.5 天，收益最直接）**
- 二选一：前端 foliate `pdf.js` 的 `crop=auto`（需接它的 PDF 渲染，改动大）；或后端在 `scan_page_enhance` 里加"四边 85 分位泛白扫描 → 裁切 + 记原始 bbox"（改动小，且与现有清洗管线同源，还能顺带治 `p32_img2` 那类整页灰底）。
- 建议走后端，验收：扫描页留白占比下降 ≥30%，正文零截断（用 OCR 字符数前后比对，跌幅 ≤1%）。

**P2 · 书摘金句卡（1 天）**
- `ReaderMarksPanel` 的高亮 → 出卡（3 主题）→ 导出 PNG / 复制 / 系统分享（Web Share API，APK 壳支持）。
- 验收：一篇材料导出 5 张卡，尺寸 1080×1080，文字不溢出（二分自适应字号），安卓端可直接分享到微信。

**P3 · 阅读时长与连续天数（0.5 天）**
- 前端心跳（可见性 + 30s 粒度）→ 后端 `reading_sessions` 表 → 聚合出今日时长、连续天数、时段分布。
- 验收：人工读 5 分钟对账误差 ≤10%；跨天/断签重算正确。

**P4 · MCP 教材域工具（1 天）**
- 在 `mcp/server.py` 加 `list_materials` / `search_materials` / `get_material_excerpts` / `create_excerpt` / `get_reading_state`，复用现有 OAuth scope 与审计。
- 验收：Claude Code 用 MCP 查出"这周读过的材料 + 我的划线"，并新建一条书摘后在 App 里看到。

## 风险

- **pdfjs 版本耦合**：foliate 的 `pdf.js` 期望 `pdfjs-dist` 的 `pdf.mjs` / `text_layer_builder.css` 内部结构，Maieutor 锁 4.10.38，升级 pdfjs 时要同步验证 foliate 的 text layer。
- **vendor 路径陷阱**：别 copy leeef 的 vendored 目录（已实测断链），一律走上游 + 自己的 sync 脚本。
- **EPUB 与教材的语义差**：教材的"页"是硬分页，EPUB 是流式；`readingAnchor` 的锚点模型要扩一维（CFI），否则进度会串。
- **AGPL 精神边界**：设计/交互可以学，代码不抄；如果哪天要抄，唯一合法路径是 Maieutor 整体转 AGPL，属产品决策不属于工程决策。
