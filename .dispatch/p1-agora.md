# p1-agora Agora 市集（最小闭环）

## 工作目录（只准改这个 worktree）
`/root/dispatch/p1-agora`

## 目标
实现登录用户可用的 Agora 市集：把自己的 world 发布/更新为市集快照、浏览搜索市集、把别人的 world 复制成自己的独立 world、下架自己的发布；前后端 + 迁移 + 测试。

## 上下文与证据
- 方案来源 `docs/plans/2026-12-15-p1-agora-profiles-avatars.md`（先读）与 `docs/plans/2026-12-15-groupchat-worlds-nuwa.md`。
- 现有 world 模型/服务：`backend/app/models/world.py`、`backend/app/services/world_service.py`（`get_owned_world`、`serialize_world`、`DEFAULT_SLOTS`、`validate_length`、`lock_user_mutation`）。
- 路由写法参考 `backend/app/routers/worlds.py`（`APIRouter(prefix=...)`、`get_db`/`get_current_user` 依赖）。
- 测试写法参考 `backend/tests/test_worlds_nuwa.py`（SQLite async、`Base.metadata.create_all`、`dependency_overrides`、直接 include router）；前端 API 写法参考 `frontend/src/services/worldsApi.ts`、页面写法参考 `frontend/src/features/worlds/WorldsPage.tsx` 的 token/状态模式。
- 现有前端世界接口：`listWorlds()` 返回 `{worlds, active_world_id}`；`World` 字段 `id,name,story,learner_profile,is_active,companions[{slot,name,bio,pronoun,personality}]`。

## 文件白名单（只准改这些）
- `backend/app/models/agora.py`（新增）
- `backend/app/services/agora_service.py`（新增，可选但建议）
- `backend/app/routers/agora.py`（新增）
- `backend/alembic/versions/20261224_111_agora.py`（新增）
- `backend/tests/test_agora.py`（新增）
- `frontend/src/services/agoraApi.ts`（新增）
- `frontend/src/features/agora/AgoraPage.tsx`（新增）
- `frontend/src/features/agora/AgoraPage.module.css`（新增）
- `frontend/src/features/agora/AgoraPage.test.tsx`（新增）

**不要改** `models/__init__.py`、`main.py`、`App.tsx`、`AppShell.tsx`、`WorldsPage.tsx`（主 agent 集成时注册模型/路由/页面入口）。需要改白名单外文件：停下，报告。

## 契约

### 数据模型 `AgoraListing`（表 `agora_listings`）
- `id` 主键；`owner_id` FK `users.id` CASCADE、索引；`source_world_id` FK `worlds.id` CASCADE；`name` String(50) 默认空；`story` Text；`learner_profile` Text；`companions_json` Text（JSON：`[{"slot","name","bio","pronoun","personality"}]` 或对象按 slot 存均可，但响应必须稳定为按 `npc_a/npc_b/npc_c` 排序的数组）；`created_at`/`updated_at` DateTime。
- `UniqueConstraint(owner_id, source_world_id, name="uq_agora_owner_source_world")`：同一用户同一源世界只保留一条发布，重复发布=更新快照。
- 迁移 `revision="20261224_111_agora"`、`down_revision="20261223_108_lesson_tutor"`；SQLite/PG 方言无关，用 `_dialect_defaults()` 写法参考 `20261221_106_worlds.py`。

### 接口（全部 `Depends(get_current_user)`，注册前缀 `/api/agora`）
列表条目响应形状（**绝不返回 owner_id / source_world_id / 用户名**）：
`{"id":1,"name":"...","story":"...","learner_profile":"...","companions":[{"slot":"npc_a","name":"...","bio":"...","pronoun":"...","personality":"..."}],"is_mine":false}`
- `GET /api/agora?q=` → `{"listings":[条目...],"total":N}`；q 去空白、≤100 字；按 `updated_at desc, id desc` 排序，最多 60 条；q 对 `name`/`story` 做大小写不敏感包含匹配（SQLAlchemy `ilike`，SQLite/PG 通用）；只列已发布行。
- `POST /api/agora/publish`，body `{"world_id": int}`，201 → 条目（`is_mine: true`）。必须校验该 world 属于当前用户（否则 404）。发布时把 world 的 name/story/learner_profile 与三个同伴的 name/bio/pronoun/personality 深拷贝进 listing；之后源 world 修改不影响快照，直到再次发布（upsert 更新 name/story/learner_profile/companions_json/updated_at，不新建重复行）。
- `DELETE /api/agora/{listing_id}` → 204 无 body；仅 owner 可删；不存在或不是自己的都 404（不泄露存在性）。
- `POST /api/agora/{listing_id}/copy` → 201 返回 `serialize_world` 形状的新 world。任何登录用户可复制（含自己）。新 world：`name = (listing.name + "（市集）")[:50]`（空则「来自市集的世界」），复制 story/learner_profile；按快照写三个同伴字段（缺失 slot 用空字段补位）；若用户此前没有 world 则新 world 为 active，否则 `is_active=False`；必须在单事务内创建 World+3 companions（用 `lock_user_mutation(db, user_id)`），复制后改新 world 不得反向影响 listing；返回前 `selectinload(World.companions)` 并 `serialize_world`。
- 越权/缺失统一 404。

### 前端
- `frontend/src/services/agoraApi.ts`：`export interface AgoraListing {...}`、`listAgora(q?: string): Promise<{listings:AgoraListing[]; total:number}>`、`publishWorld(worldId:number): Promise<AgoraListing>`、`deleteListing(id:number): Promise<void>`、`copyListing(id:number): Promise<World>`（`World` 从 `./worldsApi` 导入）。用 `apiFetch`。
- `AgoraPage.tsx`：`export default function AgoraPage({ onOpenWorlds }: { onOpenWorlds?: () => void })`（**不要改 App.tsx 路由**）。
  - 顶部 eyebrow `AGORA`、标题「市集」、说明「拿来别人的世界，或把自己的世界放上来。」。
  - 发布区：从 `worldsApi.listWorlds()` 取我的世界，`<select aria-label="选择要发布的世界">` + 按钮「发布到市集」；无世界时禁用并提示；成功后刷新列表并显示「已发布：{name}」。
  - 搜索：`<form>` 输入 `aria-label="搜索市集"` placeholder「搜索世界标题或背景」+ 按钮「搜索」，提交调用 `listAgora(q)`。
  - 列表卡片：世界名、`is_mine` 显示「我的发布」chip、三个同伴名字、story 摘要（CSS 3 行截断）；按钮「拿来用」（copyListing，成功后状态「已搬到你的世界：{name}」并显示「去我的世界」按钮调用 `onOpenWorlds?.()`）；`is_mine` 额外有「下架」按钮（deleteListing 后从列表移除；不要用 window.confirm）。
  - 状态：加载中 `loading` 文案「正在逛市集…」；空态「市集还空着。先把你的世界放上来吧。」；错误 `role="alert"` 可重试。所有按钮在请求中禁用。
  - 样式：`module.css` 用仓库 `--mx-*` token，浅/深主题可读；卡片响应式，390px 无横向溢出；按钮自带背景/前景色；不要新增全局样式。
- `AgoraPage.test.tsx`：mock `agoraApi` 与 `worldsApi`；覆盖列表渲染 + 我的发布显示下架、空态、发布调用与刷新、复制调用并显示去我的世界、下架移除、错误态；测试不依赖真实网络。

## 禁止
- 禁止任何 git 命令（add/commit/push/checkout/reset 都不行）；禁止修改白名单外文件。
- 禁止打印/写入 token、API key、连接串；禁止删库、写生产库、执行迁移到任何真实数据库。
- 禁止改现有测试迁就实现；不要用真实网络/LLM；不要新增依赖。

## 验收（自己真实跑，贴尾部输出）
```bash
cd /root/dispatch/p1-agora/frontend && npx tsc --noEmit
npx eslint src/services/agoraApi.ts src/features/agora/AgoraPage.tsx src/features/agora/AgoraPage.test.tsx
npx vitest run src/features/agora/AgoraPage.test.tsx
cd /root/dispatch/p1-agora/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_agora.py -q
```
（frontend 的 node_modules 已软链到主仓库；不要 npm install。若某命令因环境问题失败，照实报告，不要伪造通过。）

## 输出格式
- 改动文件列表（新增/修改）
- 实际接口/模型落地值（含状态码、迁移 revision）
- 质量门命令与真实尾部输出（pass/fail 数字）
- 未做/不确定/被阻塞项（直说）
