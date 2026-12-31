# M5-C 阅读器全文检索（MaiEutor）

你是本仓库的协作工程师。只做这一件事。

## 铁律
- 禁止 `git` 写命令（commit/push/reset/checkout/stash/rebase/add）
- 禁止 `docker` 命令；禁止读 `.env` / `*.env.bak*` / 密钥文件
- 只改允许清单内文件；越界就停下说明
- 不要动数据库真实数据，不要 `alembic upgrade`，不要启动/杀掉服务进程
- **另一个工程师正在改 `frontend/src/features/materials/materialModel.ts` 与新增 `pdfBlocks.ts`，你不能碰这两个文件；你独占 `MaterialReader.tsx`**

## 目标
阅读器里能搜这份资料**自己的正文**（不是全局语义检索）：输入关键词 → 命中列表（带上下文片段与出现次数）→ 点一条跳到正文对应位置并高亮该词。

## 允许清单
新增：
- `backend/app/services/material_search_service.py`
- `backend/app/routers/material_search.py`
- `backend/tests/test_material_search.py`
- `frontend/src/services/materialSearchApi.ts`
- `frontend/src/features/materials/MaterialSearchPanel.tsx`
- `frontend/src/features/materials/MaterialSearchPanel.test.tsx`
修改：
- `frontend/src/features/materials/MaterialReader.tsx`（只加：面板挂载、搜索按钮、命中跳转；别重构已有逻辑）
- `frontend/src/features/materials/MaterialReader.test.tsx`
- `backend/app/main.py`（只加一行 `include_router`）

## 后端契约
`GET /api/materials/{material_id}/search?q=&limit=&offset=`
- 登录态，按 `user_id` 校验资料归属（越权 404；复用 `get_owned_row`）
- 在 `material.content` 里做**字面匹配**（大小写不敏感，`casefold()`），不要引入全文索引/嵌入
- 返回：`{query, total, items:[{index, offset, snippet, page_no}], truncated}`，最多 50 条
- `snippet`：命中词前后各 ~40 字符，命中词用 `<em>` 包住（服务端就包，前端直接渲染纯 HTML 片段时要转义其它字符）；`page_no` 从该偏移之前最近的 `[第 N 页]` 标记解析，找不到给 null
- `limit` 默认 20、上限 50；`q` 去空格后 <1 字符返回空结果而不是 400
- 风格照抄 `backend/app/routers/materials.py` 的现有写法（依赖注入、异常、`get_owned_row`）

## 前端要求
- 阅读器顶部工具条加一个「搜正文」入口（图标 + 文案，412px 不换行不溢出）
- 面板：输入框 + 结果列表（片段 + 页码 chip + 第 N 条/共 N 条），键盘 Esc 关闭，回车搜索
- 点结果：滚动到正文中该偏移附近并**临时高亮**该词 2 秒（用文本节点 walk，别改 react 树结构；找不到偏移就退化成正则找 `query`）
- 无结果文案「正文里没有找到「xxx」」，搜索失败给重试
- 不要引入新依赖；样式走 CSS module，浅色/深色都要可读，按钮自带底色
- 412px 下不横向溢出

## 自测（真跑，贴输出结尾）
```
cd backend && python -m compileall app/services/material_search_service.py app/routers/material_search.py
cd backend && python -m pytest tests/test_material_search.py -q
cd frontend && npx tsc --noEmit
cd frontend && npx vitest run src/features/materials/MaterialSearchPanel.test.tsx src/features/materials/MaterialReader.test.tsx
```

## 报告
1. 文件清单（带 +/-）
2. 四条命令输出结尾
3. 已知限制
4. 是否触碰清单外文件（应为「无」）
