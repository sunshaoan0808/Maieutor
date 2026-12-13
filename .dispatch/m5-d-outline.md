# M5-D PDF 正文结构块 + 目录抽取（MaiEutor · 前端纯函数）

你是本仓库的协作工程师。只做这一件事。

## 铁律
- 禁止 `git` 写命令（commit/push/reset/checkout/stash/rebase/add）
- 禁止 `docker`；禁止读 `.env` / 密钥文件
- 只改允许清单内的文件；越界就停下说明
- **绝不能改 `frontend/src/features/materials/MaterialReader.tsx` 与 `MaterialSearchPanel*` / `materialSearchApi.ts` —— 另一个工程师正在改它们**
- 不要改后端、不要改 `pdfText.ts`（那是排版引擎，已有测试 6 条全绿，改坏要负责）

## 背景
PDF 正文经 `pdfText.ts: reflowPdfText()` 清洗后，小标题已经是**独立成段**的纯文本（如 `1．全 SMD 布局设计`、`1）工艺特点`、`一、概述`），但没有任何 `#` 标记。于是 `materialModel.ts: outlineOf()` 只认 markdown 标题，PDF 资料的「目录」永远为空，正文也只能整块渲染成一个 `<p>`，无法按标题分段、无法跳转。

## 目标（只做纯函数 + 类型，不碰 UI 挂载）
1. 新增 `pdfBlocks.ts`：把 reflow 后的 PDF 正文解析成有序结构块
2. 扩 `materialModel.ts: outlineOf()`：纯文本编号标题也能产出 `OutlineEntry`
3. 两个函数都必须**确定性、可单测、零副作用**

## 允许清单
新增：
- `frontend/src/features/materials/pdfBlocks.ts`
- `frontend/src/features/materials/pdfBlocks.test.ts`
修改：
- `frontend/src/features/materials/materialModel.ts`（只动 `outlineOf` 及新增导出的类型/辅助，别改已有导出行为）
- `frontend/src/features/materials/materialModel.test.ts`（只追加用例）

## 契约
```ts
export type PdfBlockKind = 'heading' | 'para' | 'page' | 'figure'
export interface PdfBlock {
  kind: PdfBlockKind
  text: string        // 去掉行首尾空白；page 块为 "[第 N 页]" 原文；figure 块为图片路径
  offset: number      // 在传入原文中的字符起点
  pageNo: number | null   // 该块之前最近的 [第 N 页] 页号
  level: number       // heading 的层级：0 = 一级(1．/一、/第一章)，1 = 二级(1）/（1）)，2 = 三级及更深；非 heading 为 0
  numbered: boolean   // heading 是否来自编号标题
}
export function parsePdfBlocks(content: string): PdfBlock[]
```
规则：
- `[第 N 页]` 单独成段 → `page` 块，并更新后续块的 `pageNo`
- `![](pdf_images/xxx.jpg)` 或 `![图 1-1](...)` 单独成行 → `figure` 块，`text` 保留原始 markdown（UI 侧再决定怎么渲染），`pageNo` 照常继承
- 编号标题（`1．`、`1.`、`1）`、`（1）`、`一、`、`第N章`、`图 N-M` 行）且整行 ≤ 40 字、不以 `。！？；：` 结尾 → `heading`，`numbered=true`
- 其它非空连续行合并为 `para` 块；空行结束段落
- 不允许把正文长句误判成 heading（有单测）

`outlineOf(content)` 增强：
- 现有 markdown `#` 行为**保持不变**（既有 6+ 用例必须继续过）
- 新增：对 PDF 文本按 `parsePdfBlocks` 的 heading 产出 `OutlineEntry`（`text`、`level`、`offset`、`id` 用现有 `headingId()`，`id` 需稳定且不重复）
- 数量上限仍走 `max` 参数（默认 60）

## 自测（真跑，贴输出结尾）
```
cd frontend && npx tsc --noEmit
cd frontend && npx vitest run src/features/materials/pdfBlocks.test.ts src/features/materials/materialModel.test.ts src/features/materials/pdfText.test.ts
```
测试至少覆盖：页码继承、图块、三级编号层级、长句不误判、markdown 回归、上限截断。

## 报告
1. 文件清单（带 +/-）
2. 命令输出结尾
3. 你在真实资料上的抽样结果（用 `frontend` 里现成的第 1 章文本片段，只贴 heading 数量与前十行标题）
4. 是否触碰清单外文件（应为「无」）
