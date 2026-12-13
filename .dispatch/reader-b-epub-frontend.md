# 任务 READER-B（B0/B1/B2）：EPUB 阅读器接入 foliate-js（MIT）

## 现状（已核实，别重复调研）

- 前端栈：React **18.2** + Vite **8.0** + TypeScript **5.2** + Radix + **CSS Modules**（无 Tailwind）；测试 = `vitest run`（vitest 4.1.5、jsdom 29）；`build` = `tsc && vite build`。
- 主阅读器 `src/features/materials/MaterialReader.tsx`（约 2300 行），PDF 已双模式：`pdfViewMode === 'pdf'` → `PdfCanvasViewer`；`'text'` → `pdfBlocks` 重排。EPUB 目前没有任何渲染分支。
- 可直接复用：`useSpeech.ts`（朗读）、`ReaderMarksPanel.tsx`（批注）、`readingAnchor.ts`（定位）、`useMaterials.ts`（含 `materialFileUrl`）。
- `pdfjs-dist` **4.10.38** 已装；`node_modules/pdfjs-dist/build/` 里有 `pdf.mjs`、`pdf.worker.mjs`，`web/` 里有 `text_layer_builder.css`、`annotation_layer_builder.css`。
- `fflate` 未安装（EPUB 解压需要）。
- 上游引擎：[johnfactotum/foliate-js](https://github.com/johnfactotum/foliate-js)，**MIT**，纯 ESM，注册自定义元素 `<foliate-view>`。
- **已实测的坑**：`/tmp/leeef/apps/reader/public/vendor/foliate-js` 是 AGPL 项目改过的副本，`view.js` 里 `import('./vendor/zip.js')`、`pdf.js` 里 `new URL('vendor/pdfjs/…')`，直接拷进 Vite 8 会 `[UNRESOLVED_IMPORT]` 打包失败。**/tmp/leeef 只许读、不许拷任何代码**（AGPL 传染 MIT 项目）。可以读它的交互（目录侧栏、进度、主题面板怎么摆），把观察写进 spec 文档。

## 要做的（三件事，别扩大）

### B0 决策文档
`docs/superpowers/specs/2026-12-13-epub-reader-scope.md`，必须写清：
- 范围：EPUB 2/3 流式（reflowable）阅读、目录、翻页、进度、字号行距。
- 非目标（首版明确不做）：MOBI/AZW3/FB2、固定版式以外的复杂排版、离线全量缓存、句级 TTS 高亮同步。
- CFI 解冻范围：仅用于 EPUB 单书内定位与高亮锚点；**不**做多端进度合并、**不**做相邻高亮自动合并。
- 许可结论：只引入 MIT 的 foliate-js 与 fflate；不引入任何 leeef 代码。
- 回滚开关：前端 feature flag（localStorage / 环境变量二选一，写明键名），关闭后材料页回退纯文本渲染。
- 从 `/tmp/leeef` 观察到的 3 条交互借鉴点（只写设计结论，不带代码）。

### B1 引入引擎（幂等脚本，不手工拷）
- `frontend/scripts/sync-foliate.mjs`：从临时 clone 的上游仓库复制**首版必需**文件到 `frontend/vendor/foliate-js/`（`view.js`、`epub.js`、`paginator.js`、`fixed-layout.js`、`search.js`、`tts.js`，以及上游自带的 `vendor/` 里 zip 实现），再从 `node_modules/pdfjs-dist` 复制 pdfjs 资源到 `frontend/public/vendor/foliate/pdfjs/`。**脚本必须幂等**（二次运行无差异）、带 `--check` 模式（仅校验不写）。
- 复制前先 `git clone --depth 1 https://github.com/johnfactotum/foliate-js` 到 `/tmp/foliate-upstream`，核实上游的 import 路径形态并在 spec 里记录（关键：上游 `view.js` 引 zip 的方式与本地 vendor 目录结构要对齐，别照搬 leeef 的路径）。
- `frontend/package.json` 加 `fflate`（用 `npm install fflate --save`，不要动其它依赖版本）。
- 在 `vite.config.*` 里如需 `optimizeDeps.exclude` 或 `assetsInclude` 才改，改必须在报告里说明原因。

### B2 组件与接线
- 新建 `src/features/materials/EpubReader.tsx`（`React.lazy` 懒加载）+ `epub.module.css`。
- 接线：`MaterialReader.tsx` 增加 `kind === 'epub'` 分支，只在此时动态 import；关闭 flag 时回退现有纯文本渲染。
- 行为：挂载 `<foliate-view>` → `open(file|blob)`；`relocated` 事件更新进度百分比；`load` 事件渲染目录（最多两级，点条目 `goTo`）；上一页/下一页按钮；字号 +2/−2 与行距（走 foliate 的 style 注入，别直接改 shadow DOM 内部节点）；卸载时 `close()`。
- TTS：只做"朗读当前可视文本"——通过 foliate 取当前内容文本，交给现有 `useSpeech`；不做逐句高亮。
- 单测 `src/features/materials/EpubReader.test.tsx`：jsdom 里没有 `<foliate-view>`，用 mock 自定义元素断言：open 收到 blob、目录项点击调 `goTo`、卸载调 `close`、flag 关闭时渲染回退文本。

## 约束

- 只动：`frontend/**`、`docs/superpowers/specs/2026-12-13-epub-reader-scope.md`。
- **禁 docker**、**禁 git commit/push/reset**、禁改 `backend/**`、禁改现有 PDF 链路行为、禁升级 React/Vite/TS 版本。
- 不许把 foliate 的 js 打进主入口 chunk（必须懒加载）。

## 验收（必须贴真实输出）

1. `cd frontend && node scripts/sync-foliate.mjs && node scripts/sync-foliate.mjs && node scripts/sync-foliate.mjs --check` — 三次都成功且无差异。
2. `cd frontend && npx tsc --noEmit`（先跑一次记基线，改后不得新增错误）。
3. `cd frontend && npx vitest run src/features/materials/EpubReader.test.tsx` 全绿。
4. `cd frontend && npx vite build` 成功；给出 `dist/assets/` 中 foliate chunk 的文件名与体积，以及**改动前后主入口 chunk 体积对比数字**（增幅 <20KB 才算过）。
5. 最终输出：spec 路径、新增依赖清单、上游 import 形态结论、上述 4 条命令的真实输出片段。
