# p1-avatars 自定义同伴头像

## 工作目录（只准改这个 worktree）
`/root/dispatch/p1-avatars`

## 目标
给世界三个同伴槽位加自定义头像：后端 `avatar_url` 字段/校验/迁移/测试；前端世界页每个同伴卡可上传、替换、移除头像，缺省/失败回退首字圆形头像。

## 上下文与证据
- 方案来源 `docs/plans/2026-12-15-p1-agora-profiles-avatars.md`（先读）。
- 现有字段：`backend/app/models/world.py` 的 `WorldCompanion`（name/bio/pronoun/personality）；序列化/服务在 `backend/app/services/world_service.py`（`serialize_companion`、`COMPANION_FIELDS`、`update_companion`、`world_snapshot`、`allowed_edit_paths`）；路由模型在 `backend/app/routers/worlds.py` 的 `CompanionPatchRequest`。
- 图片上传已有接口：`POST /api/images/upload`，前端 `frontend/src/services/imageApi.ts` 的 `uploadImageStrict(file)` 返回 `{raw_url, url, ...}`，`raw_url` 形如 `/api/uploads/images/{user_id}/{filename}`；渲染带鉴权用 `withAuthQuery(raw_url)`（`frontend/src/services/apiClient.ts`，参考 `frontend/src/features/companion/CompanionArtwork.tsx`）。
- 世界页：`frontend/src/features/worlds/WorldsPage.tsx`（同伴编辑卡）、`WorldsPage.module.css`、`WorldsPage.test.tsx`；现有测试 fixture 的 companion 没有 `avatar_url`，新字段要兼容。
- 迁移风格参考 `backend/alembic/versions/20261221_106_worlds.py`（SQLite/PG 方言无关）。

## 文件白名单（只准改这些）
- `backend/app/models/world.py`
- `backend/app/services/world_service.py`
- `backend/app/routers/worlds.py`
- `backend/alembic/versions/20261224_110_world_companion_avatar.py`（新增）
- `backend/tests/test_worlds_nuwa.py`（只允许追加新测试；不得删弱原有断言/测试）
- `frontend/src/services/worldsApi.ts`
- `frontend/src/features/worlds/WorldsPage.tsx`
- `frontend/src/features/worlds/WorldsPage.module.css`
- `frontend/src/features/worlds/WorldsPage.test.tsx`（只允许追加新测试/为新字段补 fixture 字段；不得删弱原有断言/测试）

**不要改** `backend/app/main.py`、`models/__init__.py`、`App.tsx`、`CoachSection.tsx`、`imageApi.ts`、`nuwa_service.py`。需要改白名单外文件：停下，报告。

## 契约

### 后端
- `WorldCompanion` 增加 `avatar_url: Mapped[str] = mapped_column(String(500), default="", server_default="")`；迁移 `revision="20261224_110_world_companion_avatar"`、`down_revision="20261223_108_lesson_tutor"`，`op.add_column("world_companions", sa.Column("avatar_url", sa.String(500), server_default="", nullable=False))`，downgrade `drop_column`。
- `serialize_companion` 返回增加 `"avatar_url": companion.avatar_url or ""`；`world_snapshot` 通过它自动带上。
- `CompanionPatchRequest` 增加 `avatar_url: str | None = Field(None, max_length=500)`。
- `update_companion`：`COMPANION_FIELDS` 仍只含 `name/bio/pronoun/personality`（Nuwa 的 `allowed_edit_paths` 不得出现 avatar_url）；当 `fields` 含非 None 的 `avatar_url` 时单独校验并写入：
  - 空字符串/纯空白 → 保存 `""`（清除）；
  - 非空必须匹配 `^/api/uploads/images/{user_id}/[A-Za-z0-9._-]+$`，其中 `{user_id}` 必须是当前用户 id，文件名不得含 `/`、`\`、`..`（正则已覆盖；长度≤500 且非空），否则 422「头像地址无效」。**不要求检查磁盘文件存在**（不引入磁盘依赖），不删除任何旧文件。
  - 逻辑用独立 helper（例如 `_validate_avatar_url(user_id, value)`）放 `world_service.py`，避免影响 `validate_length` 文案。
- 返回仍为 `serialize_world`（含同伴 avatar_url）。用户 A 不能把 B 的图片目录/外链/data URL 设为头像。

### 前端
- `worldsApi.ts`：`WorldCompanion` 增加 `avatar_url?: string`（可选，兼容旧 fixture）；`CompanionPatch` 增加 `avatar_url?: string`；其余签名不变。
- `WorldsPage.tsx`：
  - 每个同伴编辑卡（三个 slot）在名字/字段旁显示头像：有 `avatar_url` 渲染 `<img src={withAuthQuery(avatar_url)} alt={`${name}头像`} className={styles.companionAvatarImg} onError=...>`（失败回退首字），无头像显示圆形首字（取 `name?.trim()` 首字，空用 slot 标记），带明确背景/前景色。
  - 提供「上传头像」文件输入（`accept="image/*,.svg"`，加 `aria-label` 含同伴名，隐藏原生控件用可见按钮触发或直接可见均可）、当前有头像时显示「移除头像」按钮；上传调 `uploadImageStrict(file)` → `updateCompanion(worldId, slot, { avatar_url: res.raw_url })`，更新本地 world 状态；移除调 `updateCompanion(worldId, slot, { avatar_url: '' })`。请求中禁用对应按钮，失败在现有 `formError` 或卡片内提示（`role="alert"` 或可访问错误文案），不要用 window.alert。
  - 普通文本字段保存的 payload 不改（不把 avatar_url 混进 draft 保存，避免覆盖）。上传后清空文件 input 值以便重复选择同一文件。
  - 不新增路由/导航/全局组件；保持浅/深主题、390px 不横向溢出；头像 48-56px 圆形 `object-fit: cover`，首字头像背景/字色用 `--mx-*` token。
- 测试（`WorldsPage.test.tsx` 追加 + 运行原测试）：mock `imageApi.uploadImageStrict` 与 `worldsApi.updateCompanion`；覆盖有头像渲染 img、上传成功后以 `raw_url` 调 updateCompanion、移除传空字符串、无头像显示首字、上传失败提示；不依赖真实网络。注意 jsdom 若未 mock `withAuthQuery` 仍应可渲染。

## 禁止
- 禁止任何 git 命令（add/commit/push/checkout/reset 都不行）；禁止修改白名单外文件。
- 禁止打印/写入 token、API key、连接串；禁止删库、写生产库、执行迁移到任何真实数据库。
- 禁止改现有测试迁就实现（只允许追加测试/补 fixture 新字段）；不要用真实网络；不要新增依赖。

## 验收（自己真实跑，贴尾部输出）
```bash
cd /root/dispatch/p1-avatars/frontend && npx tsc --noEmit
npx eslint src/services/worldsApi.ts src/features/worlds/WorldsPage.tsx src/features/worlds/WorldsPage.test.tsx
npx vitest run src/features/worlds/WorldsPage.test.tsx
cd /root/dispatch/p1-avatars/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_worlds_nuwa.py -q
```
（node_modules 已软链到主仓库；不要 npm install。若现有测试因新增字段需补 fixture 字段可补，但不得删除原有断言；失败照实报告。）

## 输出格式
- 改动文件列表（新增/修改）
- 实际字段/校验/迁移落地值（含状态码、revision）
- 质量门命令与真实尾部输出（pass/fail 数字）
- 未做/不确定/被阻塞项（直说）
