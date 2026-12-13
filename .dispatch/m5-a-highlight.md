# M5-A 高亮持久化（MaiEutor）

你是本仓库的协作工程师。只做下面这一件事，别扩大范围。

## 铁律（违反即任务失败）
- 禁止执行任何 `git` 写命令：`commit / push / reset / checkout / stash / rebase / add`
- 禁止任何 `docker` 命令（镜像、compose、exec 都不许）
- 禁止读取或回显 `.env`、`*.env.bak*`、任何密钥/令牌/连接串文件
- 只改「允许清单」里的文件；清单外文件需要改动时，停下来在报告里说明，不要动
- 不要改数据库真实数据；迁移只写文件，不要执行 `alembic upgrade`
- 不要启动服务器、不要 `pkill`

## 目标
阅读器与课时页的**划词高亮**目前只在内存里，刷新即丢。要做成持久化：划词 → 高亮落库 → 重开页面还在 → 能取消。

## 允许清单（只能改这些）
新增：
- `backend/app/models/highlight.py`
- `backend/app/schemas/highlight.py`
- `backend/app/services/highlight_service.py`
- `backend/tests/test_highlights.py`
- `backend/alembic/versions/20261211_90_material_highlights.py`
- `frontend/src/services/highlightApi.ts`
- `frontend/src/features/materials/HighlightLayer.tsx`
- `frontend/src/features/materials/HighlightLayer.test.tsx`
修改：
- `backend/app/routers/materials.py`（只在文件末尾追加路由，别动已有函数）
- `frontend/src/features/materials/MaterialReader.tsx`（只做挂载与回调接线）
- `frontend/src/features/materials/MaterialReader.test.tsx`

## 后端契约
表 `material_highlights`：
- `id` PK、`user_id` FK users(id) 索引、`material_id` FK materials(id) 索引
- `chapter_id` nullable FK chapters(id)
- `quote` Text（选中文字，≤2000 字符，超长截断）
- `start_offset` / `end_offset` Integer（相对 material.content 或 chapter.content 的字符偏移；无偏移时存 -1）
- `color` String(16) 默认 `amber`
- `note` Text nullable
- `created_at` / `updated_at`（server_default=func.now()）
- 唯一约束：(`user_id`,`material_id`,`start_offset`,`end_offset`) 防重复落库

路由（全部要登录态、按 `user_id` 过滤，**不得跨用户读**）：
- `GET /api/materials/{material_id}/highlights` → 列表（按 start_offset 升序），返回 `{items:[{id,quote,start_offset,end_offset,color,note,chapter_id,created_at}]}`
- `POST /api/materials/{material_id}/highlights` body `{quote,start_offset,end_offset,color?,note?,chapter_id?}` → 201 + 新建对象；重复命中唯一约束返回已有记录（幂等，别抛 500）
- `PATCH /api/materials/highlights/{id}` body `{color?,note?}` → 更新
- `DELETE /api/materials/highlights/{id}` → 204；不属于当前用户时 404（不要 403，避免探测）

风格：照抄同目录既有 router 的写法（依赖注入 `get_current_user`、`Session`、异常类都要与仓库一致；先读 `backend/app/routers/lessons.py` 和 `backend/app/routers/review.py` 当模板）。

## 前端要求
- `highlightApi.ts`：照抄 `frontend/src/services/lessonApi.ts` 的 fetch 封装风格（含 401 处理）
- `HighlightLayer.tsx`：接收 `containerRef` + 高亮数组 + 回调，把命中的 `quote` 渲染成 `<mark>`（用 `window.getSelection` 拿到 range，不要引入新依赖；找不到 quote 就静默跳过）
- `MaterialReader.tsx`：打开资料时拉一次高亮；划词弹层里加「高亮」按钮（已有 `useMaterialTextSelection` 的 target，直接复用）；点已高亮可「取消高亮」
- 颜色只用一种 `amber`，样式走 CSS 变量，浅色/深色主题都要能看清（底与字都自带）
- 412px 不得横向溢出

## 自测（必须真跑，把命令与结果贴进报告）
```
cd backend && python -m compileall app/models/highlight.py app/schemas/highlight.py app/services/highlight_service.py app/routers/materials.py
cd backend && python -m pytest tests/test_highlights.py -q
cd frontend && npx tsc --noEmit
cd frontend && npx vitest run src/features/materials/HighlightLayer.test.tsx src/features/materials/MaterialReader.test.tsx
```
后端测试用 sqlite 内存库或仓库既有 fixture，别连生产库。

## 报告格式
1. 改了哪些文件（一行一个，带 +/- 行数）
2. 四条自测命令的真实输出结尾
3. 已知限制 / 没做的部分
4. 有没有触碰允许清单之外的文件（应当为「无」）
