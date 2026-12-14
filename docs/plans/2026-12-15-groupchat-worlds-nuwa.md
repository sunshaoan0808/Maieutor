# 群聊看懂齐 + 世界 / 女娲（Nüwa）

> **For Hermes:** 用 subagent-driven-development 逐任务执行；每个 Task 独立 commit。
> 证据来源：`/root/srlab/socratopia/FINDINGS.md` + 本轮 CDP 实测（Recess → Group Chat 页面结构/样式、Study → Worlds → Customize/Nüwa 对话改 `npc_a.md`）。

## 对方实测（本轮新证据）

- Recess 页签组：Group / Review / Pet / Notes / Flashcards / Diary / Progress；Progress 顶部文案 “Reading position is not a measure of mastery.”
- **Group Chat 页面**：顶栏 `Group Chat` + 时间 `06:32`；每条消息：40×40 头像（圆角 22%）+ 名字 14px/500 `rgb(122,114,102)`，气泡背景 `var(--surface-sunken)`（≈#F1EBDD）、圆角 16px 但左上角 6px、padding 左 16 / 右 40 / 上下 10、min-height 72、字号 15px、行高 1.75、有舞台动作描写（斜体 span `.tutor-action`）；只读无输入框。
- **世界**：`Worlds` 页 = 当前 profile（1 of 5）+ 当前 world（苏格拉底实验室）+ 三个同伴名字 + “What is a world?” 三条说明 + 4 个入口（Worlds / Companions / Customize / Agora）。
- **Nüwa**：逐字对话改世界文件。说「把邱灵霓的性格改得更严格，说话更短」→ 回复先说“我先读一下邱灵霓现在的人设”→ 改完说明改了什么 → 落盘 `Settings saved`，并自报「这一轮只修改了 npc_a.md」，最后系统核对行「（系统核对：这一轮只修改了 npc_a.md，其他设定文件没有变。）」。世界由 md 文件组成：`npc_a.md` / `npc_b.md` / `story.md` / `learner_profile.md`。
- 接口（只读参考）：`/api/world?profileId=`（worlds/active/companions）、`/api/groupchat?profileId&worldId`（messages/recentContent/usage）。

## 我们现状

- 同伴 = `CoachPersona` 预设/导入/自定义；`lesson_wrapup_service._roster` 取前三个名字。
- 群聊 = `LessonWrapup.tsx` 结课卡片里一块「他们下课后聊你」（只读 7 条、三人），**没有独立页面、没有生成中状态、没有世界/人设管理、没有 Nüwa**。
- 没有 `world` 概念（无表、无接口、无页面）。

## 任务拆分

### Task A（后端）：世界 + 同伴 + 女娲 + 群聊读取接口
- 模型：`World(id, user_id, name, story, learner_profile, is_active, created_at)`、`WorldCompanion(id, world_id, slot['npc_a'|'npc_b'|'npc_c'], name, bio, pronoun, personality)`；alembic 迁移方言无关（SQLite/PG）。
- 每个用户首次访问自动创建默认世界（同伴取现有 persona 名字 / `FALLBACK_ROSTER`）。
- 接口契约：
  - `GET /api/worlds` → `{worlds:[{id,name,story,learner_profile,is_active,companions:[{slot,name,bio,pronoun,personality}]}], active_world_id}`
  - `POST /api/worlds {name}` → 新世界（带 3 个默认同伴）
  - `PATCH /api/worlds/{id} {name?,story?,learner_profile?}`
  - `PATCH /api/worlds/{id}/companions/{slot} {name?,bio?,pronoun?,personality?}`
  - `POST /api/worlds/{id}/activate`
  - `POST /api/worlds/{id}/nuwa {message}` → `{reply, changed:[slot|'story'|'learner_profile'], world}`；Nüwa 用模型把自然语言请求变成字段编辑，**只改请求涉及的字段**，失败/非法输出重试一次后 502 不落半截；`changed` 必须是真实变更的字段；在 reply 末尾附「（系统核对：这一轮只修改了 X，其他设定没有变。）」
  - `GET /api/lessons/chapters/{chapter_id}/groupchat` → `{chapter_id, title, ready: bool, lines:[{speaker,text,kind}], generated_at}`（从 lesson_wrapups 读，无则 ready=false 不触发生成）
- `lesson_wrapup_service._roster` 改为：当前激活世界的三个同伴名优先，不足再补 persona/fallback。
- 测试：世界 CRUD、激活、越权 404、Nüwa 只改目标字段且 changed 如实、Nüwa 非法输出重试/502、roster 用世界同伴、groupchat 读取 ready/空。

### Task B（前端）：独立「下课后」群聊页（像素级看齐）
- 新页面 `features/recess/GroupChatPage.tsx`（+ module.css + test），路由 `/recess/group`（路由注册由主 agent 做，可用 `chapter` query 或记住上次章节）。
- 布局/样式照上面实测：顶栏居中 `群聊` + 时间（HH:MM，取 wrapup.generated_at）；消息：40px 圆形圆角 22% 头像（无头像用名字首字，带底/字色适配浅深两套主题）、名字 14px muted、气泡 `var(--mx-surface-2)`、圆角 16px 左上 6px、padding 16/40/10/16、min-height 72、15px/1.75；`kind==='action'` 渲染为斜体 muted span。
- 状态：无记录 → 空态「这里很安静。同伴们下课后才会来。」；有记录但加载中 → 「同伴们正在回话…」逐条浮现（≤2.5s 全部出现，`prefers-reduced-motion` 直接显示）；只读无输入框。
- 用 `GET /api/lessons/chapters/{id}/groupchat`（Task A 契约）。章节 id 来源：上次课时章节（companionStore.chapterId）或 query `?chapter=39`。
- 入口：结课卡片的群聊块标题旁加「单独看」链接到 `/recess/group`。
- 测试：空态、加载态、逐条渲染、只读（无 textarea/input）、390px 不溢出。

### Task C（前端）：世界 + 女娲页面
- `features/worlds/WorldsPage.tsx`：当前世界卡（名字、三个同伴、激活按钮）、世界列表可切换/新建、两个区块：同伴编辑（三个 slot：name/bio/pronoun/personality 文本框保存走 PATCH companions）、女娲（Customize）。
- `features/worlds/NuwaPage.tsx`：居中 “女娲：” + 说明句 + 三个建议 chip（重塑同伴性格 / 编写世界背景 / 定义同伴关系）+ 底部胶囊输入（点开后展开 textarea，发送走 `POST /api/worlds/{id}/nuwa`）；对话记录（用户/女娲两方）；收到响应展示女娲回复并刷新世界卡、显示 changed 字段；失败给可重试提示。
- 样式对齐对方（象牙底、衬线斜体关键词、胶囊按钮），但颜色全部换成本仓库 `--mx-*` tokens，浅/深两套主题都要能看；390px 不溢出。
- 路由注册由主 agent 做：导出 `WorldsPage` / `NuwaPage` 即可，**不要改 App.tsx / AppShell.tsx**。
- 测试：chip 点击填入、发送调用接口（mock）、显示回复与 changed、无世界时禁用发送、390 布局 smoke。

### 后续（本批不做，等上面落地后评估）
- 讨论课（群聊升级：翻书/上网 + 参考《书名》带出处 + 今日算力）、Agora 市集、5 个 profile、自定义同伴头像。

## 验收
- tsc=0 / eslint=0 / 相关 vitest 全绿 / pytest 全绿；真实接口验证（curl 或 CDP）贴输出；390 与 1280 截图各一。
