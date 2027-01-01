# 派单：蓝图 §10 剩余项 1 —— 高亮回顾进今日页

仓库：`/root/Maieutor`（FastAPI + React）。基线 HEAD `783606a`。
只做本单，不要改别的功能，不要 `git` / `docker` / `.env` / 版本号 / 文档（`docs/`、`issues.md`、`CHANGELOG.md` 一律禁改，由主控写）。

## 背景（已核实的事实）

- 高亮已持久化：`material_highlights` 表（`backend/app/models/highlight.py`，字段 `id/user_id/material_id/chapter_id/quote/start_offset/end_offset/color/note/locator/created_at`），服务 `backend/app/services/highlight_service.py` 已有 `list_highlights(db, user_id, material_id)` / create / update / delete。当前只有 `list_highlights` 按单本资料查，**没有跨资料「最近高亮」查询，也没有今日页入口**。
- 今日页：`frontend/src/features/today/TodayPage.tsx`（1070 行，卡片式），接口层 `frontend/src/services/todayApi.ts`。今日页已有主行动 CTA（`/api/today/primary-action`）、今日任务、项目进度、待你确认、教练建议；**没有任何高亮回顾块**（全仓 grep 过）。
- 蓝图 `docs/plans/2026-12-11-course-first-ia-blueprint.md` §1 借 Readwise 的「今日回顾 5 条高亮塞进今日页」是本单目标。
- 用户产品铁律：今日页顶部只保留一个主行动 CTA，新块**不得抢主位、不得成为同级主按钮**；块内最多 5 条，空数据显示「暂无高亮」或整块不渲染（你选更干净的那个，并在报告里说明）。

## 允许修改的文件（白名单）

后端：
- `backend/app/routers/today.py`（新增接口挂在现有 `router` 上，前缀 `/api/today`）
- `backend/app/services/highlight_service.py`（新增跨资料查询函数；不要改已有函数签名）
- `backend/tests/test_today_highlights.py`（新建）

前端：
- `frontend/src/services/todayApi.ts`（新增类型 + fetch 函数）
- `frontend/src/features/today/TodayPage.tsx`
- `frontend/src/features/today/TodayPage.module.css`（可选，复用现有 `bentoCard` 样式优先）
- `frontend/src/features/today/TodayPage.test.tsx`（补用例；如果该文件过大，允许新建 `TodayHighlights.test.tsx`）

白名单之外一律不许改（尤其 `backend/app/main.py`、`App.tsx`、`AppShell.tsx`、`MaterialReader.tsx`、迁移文件、其他测试）。

## 后端契约

`GET /api/today/highlights?limit=5`（`Depends(get_current_user)` 取 `current_user.id`，`Depends(get_db)`；`limit: int = Query(default=5, ge=1, le=20)`）：

```json
{
  "items": [
    {
      "id": 12,
      "material_id": 3,
      "material_title": "SMT 教材",
      "chapter_id": 40,
      "quote": "高亮原文……",
      "color": "amber",
      "note": "可选批注",
      "start_offset": 1024,
      "created_at": "2026-12-22T10:00:00Z"
    }
  ],
  "total": 7
}
```

- 只返回 `user_id == current_user.id` 的行，按 `created_at DESC, id DESC` 排；`total` 是该用户高亮总数，`items` 最多 `limit` 条。
- `material_title` 从 `materials` 联表取（`Material.title`，资料已删则 `null`，不要 500）；`quote` 原样返回，可截断到 300 字以内但要在报告里说明。
- 必须用 `select(...).join(Material, ...)` 或等价方式，**只做 2 条 SQL 以内**（不要 N+1）。
- 新 service 函数必须**纯读**（不要 `db.commit()`），否则会触发 `tests/test_transaction_ownership_architecture.py` 门禁。
- 序列化时间必须带 UTC（项目 `tests/conftest.py` 拦裸 datetime ISO 串；可参考 `insight_to_dict` / `UtcDateTime` 写法，或直接 `created_at.isoformat() + 'Z'` 这种明确带时区的形式，先看仓库里已有 router 怎么序列化）。

## 前端契约

- `todayApi.ts` 新增 `TodayHighlightItem` / `TodayHighlightsResponse` 类型 + `getTodayHighlights(limit?: number)`，走 `apiFetch`。
- `TodayPage.tsx` 新增一个「今日回顾」块（`<section aria-label="今日回顾">`，复用 `bentoCard`/`cardTitle` 样式）：
  - 数据用 `useQuery`（queryKey 含 `'today', 'highlights'`），失败静默不弹错（`retry: false` 或 `quiet` 均可），空数组/无数据时整块不渲染（不占位）。
  - 每条：高亮原文（最多 1–2 行截断）+ 书名；点击整条跳阅读器 `/materials?id=<material_id>&chapter=<chapter_id>`（chapter 为 null 时只带 `id`）。用 `Link`/`useNavigate` 与页面里已有写法一致。
  - 位置放在主 CTA 与今日任务之后（不要放在主 CTA 之上）；块高可控，**不得新增与主 CTA 同级的 `variant="primary"` 按钮**。
  - 412px 宽度不溢出（`max-width:100%`、长 quote 要 `overflow-wrap:anywhere` 或 line-clamp）。
- 别改已有主 CTA / 今日任务 / 教练建议行为；现有 `TodayPage.test.tsx` 的所有断言必须继续过。

## 必跑验证（自己跑，贴真实输出）

```bash
cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_today_highlights.py tests/test_highlights.py tests/test_transaction_ownership_architecture.py -q -p no:cacheprovider
cd /root/Maieutor/frontend && npx vitest run src/features/today/TodayPage.test.tsx
cd /root/Maieutor/frontend && npx tsc --noEmit
```

测试至少覆盖：
- 后端：只返回自己的高亮（另一个用户的不可见）；按时间倒序；`limit` 生效；空数据返回 `{"items": [], "total": 0}`；`material_title` 取到；未登录 401。
- 前端：有数据时渲染「今日回顾」+ 最多 5 条 + 链接 href 正确；无数据时不渲染该块；块内没有 `variant="primary"` 按钮（或断言主 CTA 仍唯一）。

## 报告格式

1. 改了哪些文件（`git status --porcelain` 贴真实输出）；
2. 三条验证命令的退出码与末尾汇总行；
3. 空数据时你选了「整块不渲染」还是「显示暂无高亮」；
4. `quote` 是否截断、截多少；
5. 未解决问题（没有就写「无」）。
不许自己 commit / push / 部署。
