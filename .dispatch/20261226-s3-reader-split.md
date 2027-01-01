# 派单 S3（P1）：`MaterialReader.tsx` 拆分首刀

仓库：`/root/Maieutor`。只做本单，不要 `git` / `docker` / `.env` / 版本号 / 文档（`docs/`、`issues.md`、`CHANGELOG.md` 禁改）。

## 背景

`frontend/src/features/materials/MaterialReader.tsx` 已 2846 行，主组件约 2000 行，是全仓最大的前端文件之一。第一步只做**低风险抽取**：把顶部/底部的纯函数与小零件挪出去，主组件不动行为。

外部引用只有：
- `MaterialsPage.tsx`：`lazy(() => import('./MaterialReader').then(m => ({ default: m.MaterialReader })))`
- `MaterialReader.test.tsx`：`import { speechHighlightRange } from './MaterialReader'` 与 `import { MaterialReader } from './MaterialReader'`
- `materialUploadStore.test.tsx`：`import { MaterialReader } from './MaterialReader'`

## 范围（只做这些，别扩大）

新建：
- `frontend/src/features/materials/readerUtils.ts`：抽出纯函数 `normalizeMatchText`、`scrollToOutlineEntry`、`closestMaterialProseBody`、`measureReadingPosition`、`scrollReaderToOffset`、`searchRangeFor`、`highlightSearchHit`、`speechHighlightRange`、`readEpubSection`、`writeEpubSection`（以文件实际内容为准；纯函数才搬，依赖组件作用域/闭包状态的不搬）。
- `frontend/src/features/materials/useMaterialTextSelection.ts`：把 `useMaterialTextSelection` hook 搬出（它依赖的 import 一并搬）。
- `frontend/src/features/materials/readerParts.tsx`：把 `StatusIcon`、`PdfFigure`、`MaterialText`、`Outline`、`ProjectsDialog` 这几个独立小部件搬出（同样，**只有不引用主组件内部 state/props 闭包变量才搬**；有内部依赖的就留在原地并在报告中列出）。

`MaterialReader.tsx` 里：
- 删除已搬走的实现，改为 import；**保底 re-export**：`export { speechHighlightRange } from './readerUtils'`，确保现有测试 import 路径不变；
- `MaterialReader.tsx` 行数目标 **≤ 2200 行**（达不到就如实报告卡在哪，不要为凑行数硬拆）。
- 组件 props、render 输出、CSS class、aria、事件行为**逐字节零变化**；不要动 `useMaterialTextSelection` 的返回结构与任何 effect 依赖数组逻辑（只搬位置）。

## 不允许

- 改任何样式 / DOM 结构 / 行为 / 文案；
- 改其他文件（`MaterialsPage.tsx`、测试文件都不要动）；如果确实需要动测试请先别动，在报告里写明；
- 新增依赖、改 tsconfig/vite 配置。

## 必跑验证（贴末尾汇总行）

```bash
cd /root/Maieutor/frontend && npx tsc --noEmit
cd /root/Maieutor/frontend && npx vitest run src/features/materials/MaterialReader.test.tsx src/features/materials/materialUploadStore.test.tsx
```

## 报告格式

1. 改动/新增文件（`git status --porcelain` 过滤 `.dispatch/`）；
2. `MaterialReader.tsx` 拆前/拆后行数（`wc -l`）；
3. 哪些候选没搬及原因；
4. 两条验证命令的退出码 + 末尾汇总行；
5. 未解决问题（没有写「无」）。不许自己 commit / push / 部署。
