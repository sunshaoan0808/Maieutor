# p1-profiles 5 个学习档案（最多 5 份）

## 工作目录（只准改这个 worktree）
`/root/dispatch/p1-profiles`

## 目标
实现账号内最多 5 份学习者档案：后端表/服务/接口/迁移/测试，前端 `ProfileSwitcher` 组件与世界页接入（昵称、性别、教学语言，创建/切换/编辑）。

## 上下文与证据
- 方案来源 `docs/plans/2026-12-15-p1-agora-profiles-avatars.md`（先读）；竞品证据 `/root/srlab/socratopia/FINDINGS.md`：Profile = 昵称/性别/教学语言（8 语种），最多 5 个 profile；Worlds 页显示当前 profile（1 of 5）。
- 路由依赖写法参考 `backend/app/routers/worlds.py`；服务里并发计数用 `app.utils.mutation_lock.lock_user_mutation`；时间用 `app.utils.utc.utc_now_db`。
- 测试参考 `backend/tests/test_worlds_nuwa.py`（SQLite async + FastAPI 独立 app + 直接 include router）。
- 前端参考 `frontend/src/services/worldsApi.ts`（`apiFetch`）、`frontend/src/features/worlds/WorldsPage.tsx` 的 header/JSX 与 `WorldsPage.module.css` 的 `--mx-*` 主题写法。

## 文件白名单（只准改这些）
- `backend/app/models/learner_profile.py`（新增）
- `backend/app/services/learner_profile_service.py`（新增）
- `backend/app/routers/learner_profiles.py`（新增）
- `backend/alembic/versions/20261224_109_learner_profiles.py`（新增）
- `backend/tests/test_learner_profiles.py`（新增）
- `frontend/src/services/profilesApi.ts`（新增）
- `frontend/src/features/profiles/ProfileSwitcher.tsx`（新增）
- `frontend/src/features/profiles/ProfileSwitcher.module.css`（新增）
- `frontend/src/features/profiles/ProfileSwitcher.test.tsx`（新增）
- `frontend/src/features/worlds/WorldsPage.tsx`（仅允许加 import 与在页面 header 后渲染 `<ProfileSwitcher />` 一处；不要改世界逻辑）

**不要改** `models/__init__.py`、`main.py`、`App.tsx`、`AppShell.tsx`、`WorldsPage.test.tsx`（主 agent 集成时注册模型/路由）。需要改白名单外文件：停下，报告。

## 契约

### 后端模型/迁移
- `LearnerProfile` 表 `learner_profiles`：`id` PK；`user_id` FK `users.id` CASCADE 索引；`name` String(30) 非空默认空；`gender` String(16) 默认 `"unspecified"`，CheckConstraint `gender IN ('female','male','other','unspecified')`；`teaching_language` String(12) 默认 `"zh-CN"`；`is_active` Boolean 默认 false；`created_at` DateTime。
- 迁移 `revision="20261224_109_learner_profiles"`、`down_revision="20261223_108_lesson_tutor"`，SQLite/PG 方言无关（参考 `20261221_106_worlds.py`）。
- 常量：`MAX_PROFILES = 5`；`SUPPORTED_GENDERS = ("female","male","other","unspecified")`；`SUPPORTED_LANGUAGES = ("zh-CN","en-US","ja-JP","ko-KR","fr-FR","de-DE","es-ES","pt-BR")`。

### 服务/接口（全部 `Depends(get_current_user)`，前缀 `/api/profiles`）
状态响应统一形状：
`{"profiles":[{"id":1,"name":"学习者","gender":"unspecified","teaching_language":"zh-CN","is_active":true}],"active_profile_id":1,"max_profiles":5}`
- 惰性默认：用户没有任何档案时，首次 GET 创建 `name="学习者", gender="unspecified", teaching_language="zh-CN", is_active=True` 并返回。所有写操作也先确保默认存在。
- `GET /api/profiles` → 状态响应；按 `created_at asc, id asc` 排序，`active_profile_id` 为 `is_active` 那行或 None。
- `POST /api/profiles`，body `{"name": str, "gender"?: str, "teaching_language"?: str}`，201 → 状态响应。`name` 去首尾空白后 1–30 字（空→422「档案名称不能为空」）；gender/teaching_language 只允许上述枚举（非法→422），缺省 `unspecified`/`zh-CN`；先 `lock_user_mutation`，已有 5 份时再建 → 422「最多只能有 5 个学习档案」；已有 >0 份时新档案 `is_active=False`（只有 0 份时首份 active）。
- `PATCH /api/profiles/{profile_id}`，body 同 POST 但字段全可选；只查当前用户的行（不属于→404）；空 name→422；返回状态响应；不改变 is_active。
- `POST /api/profiles/{profile_id}/activate` → 状态响应；先 `lock_user_mutation`；将本用户所有行 `is_active=False` 再把目标行置 True；目标不属于当前用户→404；同一事务提交。
- 不实现 DELETE（P1 只增/改/切，档案最多 5 个）。
- 不修改 goals/materials/worlds 的归属；本单是账号级学习档案槽。

### 前端
- `profilesApi.ts`：
  `export type LearnerGender = 'female'|'male'|'other'|'unspecified'`
  `export type TeachingLanguage = 'zh-CN'|'en-US'|'ja-JP'|'ko-KR'|'fr-FR'|'de-DE'|'es-ES'|'pt-BR'`
  `export interface LearnerProfile {...}`、`export interface ProfilesState {profiles:LearnerProfile[]; active_profile_id:number|null; max_profiles:number}`
  `listProfiles()`, `createProfile(input: {name:string; gender?:LearnerGender; teaching_language?:TeachingLanguage})`, `updateProfile(id, input: {name?:string; gender?:LearnerGender; teaching_language?:TeachingLanguage})`, `activateProfile(id)` 全部返回 `Promise<ProfilesState>`，走 `apiFetch('/api/profiles...')`。
  导出 `GENDER_OPTIONS`、`LANGUAGE_OPTIONS`（`{value,label}`：性别 女/男/其他/不透露；语言 简体中文/English/日本語/한국어/Français/Deutsch/Español/Português）供组件使用。
- `ProfileSwitcher.tsx`：默认导出 `ProfileSwitcher({ onChanged }: { onChanged?: () => void })`。
  - 挂载调 `listProfiles()`；紧凑一行显示 `学习档案 {activeIndex+1}/{profiles.length}（{activeName}）`（末尾「/5」用 max_profiles；例如 `学习档案 1/5`），加一行可点的档案 chip 切换；点击非当前档案调用 `activateProfile(id)` 后更新状态并 `onChanged?.()`；失败给 `role="alert"` 文案。
  - 「新档案」按钮：`profiles.length >= max_profiles` 时禁用并显示「已满 5 个」；点击在**同一栏下方展开内联表单**（别做层层 modal）：名称 input maxLength 30、性别 select、教学语言 select、保存/取消；保存调 `createProfile` 并更新状态；空名前端提示「档案名称不能为空」。
  - 「编辑当前档案」按钮：展开同样的内联表单（用当前值预填），保存调 `updateProfile(activeId)`。
  - 加载中显示「正在读取学习档案…」；请求中按钮禁用；无档案/失败时可重试；不自动创建（后端 GET 会创建默认）。
  - 样式全部 `--mx-*` token，按钮自带背景/前景色，chip 可换行，390px 无横向溢出；不要引入新组件库。
- `WorldsPage.tsx`：仅加 `import ProfileSwitcher from '../profiles/ProfileSwitcher'` 和 header 之后 `<ProfileSwitcher />`；保持原有 world 逻辑与测试通过（`ProfileSwitcher` 的 fetch 失败必须被组件捕获，不能抛未处理异常影响世界页）。
- `ProfileSwitcher.test.tsx`：mock `profilesApi`；覆盖显示 `1/5`、切换档案调用 activate 并触发 onChanged、创建表单保存、第 5 份时新档案禁用、编辑当前档案、空名校验/错误提示；不依赖真实网络。

## 禁止
- 禁止任何 git 命令（add/commit/push/checkout/reset 都不行）；禁止修改白名单外文件。
- 禁止打印/写入 token、API key、连接串；禁止删库、写生产库、执行迁移到任何真实数据库。
- 禁止改现有测试迁就实现；不要用真实网络；不要新增依赖。

## 验收（自己真实跑，贴尾部输出）
```bash
cd /root/dispatch/p1-profiles/frontend && npx tsc --noEmit
npx eslint src/services/profilesApi.ts src/features/profiles/ProfileSwitcher.tsx src/features/profiles/ProfileSwitcher.test.tsx src/features/worlds/WorldsPage.tsx
npx vitest run src/features/profiles/ProfileSwitcher.test.tsx src/features/worlds/WorldsPage.test.tsx
cd /root/dispatch/p1-profiles/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_learner_profiles.py -q
```
（node_modules 已软链到主仓库；不要 npm install。若现有 WorldsPage 测试需要环境 mock 才能通过，优先让组件自捕错，不改测试；确实做不到就如实报告。）

## 输出格式
- 改动文件列表（新增/修改）
- 实际接口/模型落地值（含状态码、迁移 revision、上限错误文案）
- 质量门命令与真实尾部输出（pass/fail 数字）
- 未做/不确定/被阻塞项（直说）
