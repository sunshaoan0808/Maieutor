# EPUB 阅读器（B 线 spec）

- 日期：2026-12-13
- 状态：B1/B2 已落地（未提交），B3 进度持久化待接后端
- 相关：`docs/leeef-reader-absorb.md`、`docs/plans/2026-12-13-reader-experience-refresh.md`

## 1. 目标与非目标

**目标**：素材里 `kind === 'epub'` 的书能像 PDF 一样在阅读页直接读——目录可跳、上下节可翻、样式跟着 App 主题走，不再退回「抽文本 + Markdown 渲染」。

**非目标（本轮不做）**：
- 分页（foliate `paginator.js` 需要精确容器测量 + 双栏摊开，手机端单栏滚动体验已够）
- 脚注弹层、书内搜索 UI、TTS（`search.js`/`tts.js` 已 vendor 但未接 UI）
- 标注/划词锚点（CFI 已可用，等 B3 把 `reading_state` 落地后再做）

## 2. 关键决策

### D1 只 vendor foliate-js 的最小闭包，不带 `view.js`

`johnfactotum/foliate-js` 是 MIT，`leeef-reader` 是 AGPL-3.0——**AGPL 本体代码一律不搬**（会传染 MIT 项目）。
leeef 里 `public/vendor/foliate-js/` 的副本也被改过路径（`import('./vendor/zip.js')`、`new URL('vendor/pdfjs/…')`），直接用在我们 Vite 8 下打包失败（已实测）。

所以走**上游原版 + 自己 sync**：

- 固定 commit `78914aef4466eb960965702401634c2cb348e9b1`
- 白名单 7 个 js：`epub.js`、`epubcfi.js`、`progress.js`、`overlayer.js`、`text-walker.js`、`paginator.js`、`search.js` + `LICENSE`
- 依赖闭包已核：`epub.js → epubcfi.js`，其余五个文件**没有任何相对 import**
- `view.js` 不带：它带 `./vendor/zip.js`、`./vendor/fflate.js`、`vendor/pdfjs/*` 一串动态 import，是用全家桶阅读器的胶水；我们需要自己写 React 外壳

同步脚本：`frontend/scripts/sync-foliate.mjs`
```bash
node scripts/sync-foliate.mjs          # 同步（幂等，内容相同不动 mtime）
node scripts/sync-foliate.mjs --check  # CI：不一致 exit 1
```
落盘目录 `frontend/vendor/foliate-js/`，附 `UPSTREAM.md` 记录 repo/commit/许可。

### D2 解包自己写（fflate），不给 foliate 传 zip

foliate 的 `EPUB` 构造器只认 `loadText/loadBlob/getSize/sha1` 四个回调，不认识 zip。
我们在 `frontend/src/features/materials/epub/epubZip.ts` 里用 `unzipSync` 一次性展开成 `路径 → 字节`，再包成这四个回调。

好处：单测不需要 DOM/网络（内存里 `zipSync` 造一本 mini EPUB 就能跑），同一份 entries 还能复用给封面/TOC。
体积上限 `MAX_EPUB_BYTES = 200MB`，防误传大包把标签页干崩。

### D3 渲染：`section.createDocument()` → iframe `document.write`

- `createDocument()` 会把 CSS/图片资源替换成 `blob:` URL，天然解决相对路径问题
- 写进同源 `about:blank` iframe，`sandbox="allow-same-origin"`（不加 `allow-scripts`，书里的内联 JS 一律不执行）
- iframe 内自带一份排版基线 `CONTENT_CSS`（不继承 App 样式），含 `prefers-color-scheme` 深色

### D4 章节进度先存 localStorage

key：`maieutor:epub:section:<materialId>`，只记章节序号。
B3 要接后端 `reading_state`（CFI + 百分比），落地后把这个临时存储迁走，**不要长期两套并存**。

## 3. 文件清单

| 文件 | 作用 |
|---|---|
| `frontend/scripts/sync-foliate.mjs` | 上游同步/校验 |
| `frontend/vendor/foliate-js/*` | vendored MIT 代码（勿手改） |
| `frontend/src/types/foliate.d.ts` | 最小类型声明 |
| `frontend/src/features/materials/epub/epubZip.ts` | 解包 + source 适配 + TOC 平铺 |
| `frontend/src/features/materials/epub/epubZip.test.ts` | 10 个单测（含真解析 mini EPUB） |
| `frontend/src/features/materials/epub/EpubReader.tsx` | React 外壳 |
| `frontend/src/features/materials/epub/epubReader.module.css` | 浅色为主 + 深色兜底 |
| `frontend/src/features/materials/MaterialReader.tsx` | `kind === 'epub'` 分支接入 |

## 4. 验收

- `node scripts/sync-foliate.mjs --check` → `[check] ok: 8 files @ 78914aef4466`
- `npx vitest run src/features/materials/epub` → 10 passed（含 `openEpub` 真解析 + `createDocument` 渲染）
- `npx tsc --noEmit` → 空输出
- `npx eslint …` → 空输出
- `npx vite build` → 成功，EPUB chunk 体积见构建日志
- 真书三本（B5）：见下一节

## 5. 已知坑

1. `loadText` 缺失资源必须返回 `null`（foliate 依赖 `if (!str) return null`），返回 `''` 会让 OPF 解析走偏。
2. `loadBlob` 缺失资源要**抛错**——静默返回空 Blob 会让 `createDocument` 卡住而不是报错。
3. 部分老 EPUB 的 `container.xml` 条目大小写不一致，`lookup()` 做了小写兜底但会牺牲一次 O(n) 扫描。
4. nav 里的 href 相对 nav 文件、`section.id` 相对 OPF，多数书一致，不一致时用 `endsWith` 兜底（`jumpTo`）。
5. foliate 的 `metadata` 是 `Map`-like 而非 plain object，别直接 `Object.entries`（本轮没用到）。
