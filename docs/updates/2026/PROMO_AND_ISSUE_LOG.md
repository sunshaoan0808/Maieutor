# Maieutor 问题排查、优化思路与宣传亮点总账（2026）

> 本文档持续记录每次**真实用户反馈**与**产品体验自查**中发现的问题、根因分析、解决思路以及可直接用于公众号 / 社区 / Release 的**宣传亮点话术**。
> 每次排查并修复问题或上线功能优化后，由协作 AI 按时间倒序追加维护（最新条目放在最上方）。

---

## 2026-12-31 修复移动端关闭左侧导航栏后左上角误弹「打开导航」黑框提示

- **发现来源**：真实移动端实测反馈（点击左侧边栏任意导航项跳转后，左上角弹出黑色「打开导航」浮框压在标题上方，必须再随便点一下屏幕才消失）。
- **问题现象（用户痛点）**：
  - 手机端每次通过左侧抽屉切换页面，顶部 `☰` 按钮下方都会莫名挂着一个黑色提示框「打开导航」，遮挡页面标题，体验像卡死的悬浮气泡。
- **真实根因**：
  - `AppShell.tsx` 移动端 `☰` 按钮由 `<RDialog.Trigger asChild>` 包裹 `<IconButton label="打开导航">`，而 `IconButton` 默认套了一层 Radix `<Tooltip>`；当侧边抽屉关闭时，Radix Dialog 会自动将焦点归还给触发器 `☰`，Radix `<Tooltip>` 收到 `focus` 后便在纯触屏手机上强行弹出了悬停提示框，直到用户再次点击别处失焦才消失。
- **解决思路与落地方式**：
  1. `frontend/src/app/shell/AppShell.tsx`：为仅移动端显示的 `打开导航` 按钮加上 `noTooltip`（保留 `aria-label="打开导航"` 无障碍语义）；
  2. `frontend/src/ui/controls.tsx` 与 `controls.module.css`：为 `IconButton` 的工具提示标记 `hoverOnly`（`data-hover-only="true"`），在纯触屏设备 `@media (hover: none) and (pointer: coarse)` 下彻底禁止悬停型图标提示框因焦点归还或轻触而残留弹窗，桌面端鼠标悬停与键盘提示完全不受影响。
- **宣传 / 复盘亮点**：
  - 「告别手机端“幽灵黑框”」：修复移动端切换侧栏导航或关闭弹窗后图标按钮残留悬停提示气泡的问题，全站手机端切换页面更清爽干脆。

---

## 2026-12-31 移动端 PWA 学习路线排布舒展化与思维导图/流程图双指缩放升级

- **发现来源**：真实用户反馈（「感觉目前移动端 PWA 的学习路线那块 UI 比较拥挤，还有思维导图也不能缩放，手机上随时随地学习还可以再优化一下交互」）。
- **问题现象（用户痛点）**：
  1. **移动端学习路线严重拥挤**：手机竖屏下「学习路线」页面竟仍试图并排显示左侧路线图与右侧详情栏，加上顶部多行堆叠的阶段跳转胶囊、阶段标题与首节点重叠、资料页内嵌路线步骤被横向挤压，阅读和点击体验很局促；
  2. **移动端思维导图与流程图无法缩放**：`MindmapCanvas` 与 `MermaidCanvas` 仅支持桌面鼠标滚轮缩放，缺少双指捏合缩放（pinch-to-zoom）与触控放大/缩小按钮，手机上只能被迫停在 40%～60% 的极小缩放比例，且 `MermaidCanvas` 依赖桌面 `movementX/Y` 导致手机单指拖拽失灵。
- **真实根因**：
  1. `frontend/src/features/roadmap/roadmap.module.css` 中基础 `.columns` / `.headCard` 声明写在 `@media (max-width: 920px)` 之后，层叠顺序意外覆盖了移动端的单列折叠规则；`roadmapMapModel.ts` 在窄屏模式下沿用了桌面端阶段头留白高度（96px）；`MaterialWorkspacePanel` 移动端步骤正文被 `calc(100% - 3rem)` 挤在序号旁；
  2. `diagramZoom.ts` 仅实现 `useDiagramWheel`，`MindmapCanvas.tsx` 与 `DiagramControls.tsx` 均未跟踪多指指针集合，也未渲染悬浮 `+ / 适应 / −` 触控缩放条；移动端全屏弹窗仍保留外边距未贴边适配安全区。
- **解决思路与落地方式**：
  1. **思维导图与流程图全触控缩放升级**（`diagramZoom.ts`、`MindmapCanvas.tsx`、`DiagramControls.tsx`、`RichVisualBlock.tsx`、`MindmapBlockCard.tsx`）：
     - 新增 `pinchTransform` 多指捏合缩放与双指中心点平移算法，统一支持单指拖拽 + 双指捏合缩放 + 抬起一指无跳变续拖，同步修复 `MermaidCanvas` 移动端拖拽；
     - 在导图与流程图画布右下角新增 Apple HIG 悬浮毛玻璃缩放胶囊（`−` / `百分比点击适应屏幕` / `+`，移动端 36×36 舒适热区），移动端优化触控提示文案与节点详情浮层避让，并将移动端全屏视图升级为贴边全屏（适配 `env(safe-area-inset-*)`）；
  2. **移动端 PWA 学习路线全面舒展化**（`roadmap.module.css`、`RoadmapPage.tsx`、`RoadmapMap.tsx`、`roadmapMapModel.ts`、`roadmapMap.module.css`、`roadmapCanvas.module.css`、`MaterialWorkspacePanel.tsx`、`materialWorkspace.module.css`）：
     - 修正 `roadmap.module.css` 媒体查询层叠顺序，确保 `<= 920px` 稳定单列排布；窄屏模式扩大阶段头留白与节点间距彻底消除文字与首节点重叠；阶段跳转胶囊改为单行横向流畅滑动；
     - 在移动端路线图与详情区之间新增粘性选中节点快捷栏（显示当前选中节点并支持一键「查看详情」平滑滚动或直接进入学习）；资料页学习路线步骤改为全宽纵向呼吸卡片；
  3. **验收**：前端 `src/ui/`（102/102）+ `src/features/roadmap/` & `Phase2WorkspaceAndChapter`（79/79）+ `src/i18n/i18n.test.ts` 全绿，`tsc --noEmit`、`eslint` 与 CSS token 审计 0 报错。
- **宣传 / 复盘亮点**：
  - 「手机 PWA 随时随地爽学」：思维导图与流程图全面支持双指捏合缩放、单指流畅拖拽、悬浮触控缩放胶囊与贴边全屏；移动端学习路线彻底告别双栏挤压与文字撞车，单手刷路线、点节点直达精讲一气呵成。

---

## 2026-12-31 修复手机锁屏/切后台导致「已工作耗时」误算等待时长

- **发现来源**：真实用户手机端截图复查（后端实际 2 分 40 秒完成回复，但因用户发送后锁屏切后台 21 分钟再解锁，前端界面显示 `已工作 23m 58s`）。
- **问题现象（用户痛点）**：
  - 手机或桌面标签页在 AI 回复期间锁屏/休眠后，再次点亮屏幕时，进度胶囊显示「已工作 二十多分钟」，让用户误以为 AI 慢得离谱。
- **真实根因**：
  - `frontend/src/features/coach/useChatController.ts` 仅用浏览器本地 `Date.now() - turnStartedAt` 计算完成耗时，手机切后台冻结 JS 事件循环期间的锁屏等待时长全部被算进了 AI 工作耗时；后端 SSE 结束前未透传服务端真实执行时长。
- **解决思路与落地方式**：
  1. `backend/app/routers/chat.py` 使用 `time.perf_counter()` 记录单轮流式生成的服务端真实耗时，在发送 `[DONE]` 前透出 `{"type": "turn_metrics", "elapsed_ms": ...}`；
  2. `frontend/src/services/chatApi.ts` 与 `useChatController.ts` 解析 `onTurnMetrics` 回调并优先使用服务端 `elapsed_ms`，断流等兜底场景继续回退本地计时；
  3. 补充 `chatApi.test.ts` 单测验收并发布上线。
- **宣传 / 复盘亮点**：
  - 「耗时显示只算 AI 真干活的时间」：手机发完问题锁屏去忙别的、过会儿回来解锁，显示的是后端真实思考与工具执行耗时，不再把锁屏时长误算成 AI 卡顿。

---

## 2026-12-31 落地「多本同类资料取长补短・跨书择优路由」与难度分层蒸馏

- **发现来源**：产品架构与高频学习场景深化（用户在同一学科文件夹导入 3–4 本不同作者的《高等数学》教材/讲义/习题集时，希望区分基础入门、中阶进阶与拔高习题的难度梯度，并让教练按知识点「集百家之所长」择优讲解和出题，而不是把多本书压平成一张雷同摘要）。
- **问题现象（用户痛点）**：
  1. 旧版单篇/单章蒸馏缺少概念深度与例题/课后习题的难度分层信息，教练无法判断某份资料适合零基础入门还是中高难度拔高；
  2. 旧版文件夹跨篇蒸馏按“单书分章”设计，会主动把多本不同作者的书压平成一套无出处的单一骨架，抹平了作者风格差异、符号口径差异和“哪本书哪一章讲得最透”的互补优势。
- **真实根因**：
  - `material_distillation_service.py` 未抽取 `difficulty_profile`；`folder_distillation_service.py` 复用了单一 `BookDistillationOutput` 且未输入多章书的章节级明细，也未把 `source_material_ids` 与跨书路由字段透出给主教练工具与前端抽屉。
- **解决思路与落地方式**（详见 `docs/updates/2026/2026-12-31-multi-book-cross-source-difficulty-routing.md`）：
  1. **单篇/单章/全书难度分层画像**：新增向后兼容的 `difficulty_profile`（`基础入门 / 中阶进阶 / 拔高拓展 / 阶梯综合`，如实区分正文概念深度与课后习题难度），同步透出到单篇蒸馏接口、章节教学 Prompt 与教练 `read_distilled_knowledge` 工具；
  2. **文件夹多书互补合成与防幻觉择优路由**：升级 `folder_distillation_service.py` 自动识别 `sequential_chapters / parallel_multi_source / mixed`，输入富化至章节级与题集难度信号，输出「各资料难度与擅长画像 `source_profiles`」「按知识点难度梯度择优路由表 `topic_routing_map`（严格校验真实 `material_id`/`chapter_id`）」与「多书视角与口径对照 `perspectives_and_tensions`」，同步升级无损多批次归并、教练读取接口与 `SKILL.md` 导出；
  3. **前端抽屉完整呈现**：单篇抽屉展示难度分层条，文件夹抽屉新增「各资料难度与擅长画像」「按知识点跨书择优路由（可一键跳转至推荐资料/章节）」「多书视角与口径对照」，延续默认 6 条 + 一键展开全部的清爽体验。
- **宣传 / 复盘亮点**：
  - 「多本教材集百家之所长，基础/进阶/拔高一眼分明」：往同一个学科文件夹丢进多本不同作者的教材与习题集，启问不再粗暴合并成千篇一律的摘要，而是自动标出每本书的难度梯度与擅长章节，生成按知识点择优的跨书学习路线，教练也会按你的当前水平精准挑“讲这一块最透的那本书”来教你。

---

## 2026-12-31 目标/任务与资料生命周期彻底解耦 + 双层渐进蒸馏读取策略上线

- **发现来源**：产品架构深度复盘与真实使用体验反馈（用户发现学习目标/任务被强绑定到单份文件既反直觉又易误删，同时希望教练能优先读已蒸馏知识地图省 token 提速、深学细节时再按需回查原文）。
- **问题现象（用户痛点）**：
  1. **资料与目标强耦合**：点开单份文件就会在后台自动生成单文件碎目标（`学习《xxx》`），且删除资料会级联删掉关联目标与任务；
  2. **已蒸馏知识未成为教练首轮入口**：`read_distilled_knowledge` 不在常备核心工具里，用户自然提问「第 3 章有哪些知识点、帮我排计划」时教练往往直接反复切片读几万字原文，既慢又费 token；且 12,000 字符上限会把 12–15 张卡的长章节蒸馏轻微截尾。
- **真实根因**：
  1. `Material.goals` 配了 `cascade="all, delete-orphan"`，`material_workspace_service.py` 每次准备资料都会自动调用 `_ensure_active_material_goal`，前端 `MaterialWorkspacePanel` 也用 `!workspace.goal_id` 触发自动准备；
  2. `tool_registry.py` 的 `CORE_HOT_TOOLS` 未包含 `read_distilled_knowledge`（仅靠冷门正则词触发），`result_cap=12000` 偏紧，且缺少「先蒸馏导航、深学按需查原文」的双层阅读引导。
- **解决思路与落地方式**（详见 `docs/updates/2026/2026-12-31-goal-material-decoupling-and-two-layer-distillation.md`）：
  1. **目标/任务与资料彻底松绑**：取消 `Material.goals` 级联删除，删资料与笔记看齐仅置空 `Goal.material_id`（保留所有目标、任务和番茄钟关联）；停掉打开单份文件自动建单文件目标；同步更新前端 `MaterialWorkspacePanel`、4 处删资料/删文件夹确认弹窗文案与新建目标可选提示；
  2. **双层渐进蒸馏读取**：将 `read_distilled_knowledge` 晋升为常备核心工具（同步写入 `CORE_TOOL_NAMES`），把 `result_cap` 放宽至 `24000` 完整保留全部知识卡，补齐 `scope="document"` 与友好回执标签「已蒸馏知识地图」，并在工具说明、索引提示和教练引导词中落地「一层先看蒸馏地图、二层深学按需回查原文」策略；
  3. **真实长章节实测对比**（4.96 万字第 10 章 / 12 蒸馏卡）：纯蒸馏 1 次调用仅 33.9 ms、省 71%～84% Token；「蒸馏地图 + 定点查原文」2 次调用仅 37.8 ms、省 76%～82% Token，端到端聊天体感提速 3×～5× 且完整保留公式/协议/实验原表精度。
- **宣传 / 复盘亮点**：
  - 「书架归书架，计划归计划」：资料库随便整理删改，你的学习目标、任务清单和打卡记录纹丝不动，也不再被莫名其妙塞一堆单文件目标。
  - 「蒸馏当导航地图，原文当放大镜」：教练默认先用蒸馏骨架秒懂整章全貌、快速排计划（省 70%～84% Token、提速 3～5 倍），真正深学细节时再精准翻回原文核对公式、代码与原表，又快又准。

---

## 2026-12-31 修复删除无关资料时误删每日计划任务导致批量改期报 404 的隐患

- **发现来源**：真实使用反馈（点击批量调整学习任务确认卡「确认调整任务」时，左下角弹出 `任务 #248 不存在或无权操作`）。
- **问题现象（用户痛点）**：
  - 用户先通过教练生成了 12 月 31 日的 10 条第 3 章学习清单，随后又让教练生成了拆分为 3 天的批量改期确认卡；在点击确认前删除了一份无关资料，结果确认卡片时报错 `任务 #248 不存在或无权操作`，同时 12 月 31 日计划里的 10 条任务也被静默清空变成「关联任务已删除」。
- **真实根因**：
  1. `backend/app/services/agent_service.py` 中 `add_daily_plan_items` 在未指定 `goal_id` 时，按 `updated_at DESC, id DESC` 盲目取第一条活跃目标（`goals[0]`），把通用的每日待办静默挂进了最新导入资料自动生成的资料绑定目标（`Goal.material_id IS NOT NULL`）下；
  2. `Material.goals` 带有 `cascade="all, delete-orphan"`，后续用户删除那份无关资料时，连带级联删除了该目标及误挂在下面的全部 10 条每日任务；
  3. `execute_update_task` 在草案任务已被删除时仅抛出模糊的 `任务 #248 不存在或无权操作`，缺少任务名称与明确引导。
- **解决思路与落地方式**：
  1. **源头隔离**（`agent_service.py`）：`add_daily_plan_items` 隐式选择默认归属目标时，只选择不绑定单份资料的独立活跃目标（`Goal.material_id IS NULL`），若无则自动创建独立「日常安排」目标，彻底杜绝每日待办被无关资料“绑架”；
  2. **删资料兜底保护**（`material_service.py`）：`MaterialService._delete_material_dependents` 在删除资料前，自动识别挂在该资料目标下、但未绑定章节且已关联到用户每日计划（`DailyPlan`）的独立任务，先安全迁移到独立活跃目标（或「日常安排」）后再删资料，兼顾历史数据安全与正常资料章节任务清理；
  3. **报错文案清晰化**（`coach_omniscient_tools.py`）：`execute_update_task` 遇到已失效任务时，给出包含任务标题与失效条数的清晰中文提示，不再只甩出难懂的内部 ID 与「无权操作」；
  4. **测试与现场修复**：在 `test_regex_and_hard_limit_audit_regressions.py` 新增端到端回归测试覆盖以上 3 点；同步将用户被误删的 10 条第 3 章任务按原编号恢复到对应书籍独立目标下，原 12 月 31 日每日计划与待确认改期卡片立即可正常使用。
- **宣传 / 复盘亮点**：
  - 「删资料不伤日常计划」：彻底隔离了每日待办与单份资料生命周期，清理旧资料时绝不会误伤你精心拆好的学习清单，批量改期与每日打卡更安心。

---

## 2026-12-31 认知骨架抽屉支持「默认展示前 6 张 + 一键展开全部」（消除卡片总数与展示数不一致疑惑）

- **发现来源**：产品主理人/用户自查反馈（文档顶部显示「已蒸馏 · 12 卡」与「整篇知识蒸馏完成（12 个核心知识卡）」，但下方「已核验知识边界卡片」仅看到 6 张灰底卡片且没有任何展开提示）。
- **问题现象（用户痛点）**：
  - 后端实际已完整蒸馏并存储了全部 12 张核心知识卡，但前端认知骨架抽屉写死了 `.slice(0, 6)` 只渲染前 6 张，且未标明分组总数、也未提供「展开全部」入口，导致用户误以为丢了一半卡片或展示异常。
- **真实根因**：
  - `frontend/src/features/materials/DistillationProgressBar.tsx` 中认知骨架抽屉组件（`SkeletonDrawer`）对 `docConcepts`、`mentalModels`、`conceptChain`、`heuristics`、`traps`、`honestLimits` 均硬编码了 `.slice(0, 6/5/4)`，缺少展开状态与切换按钮。
- **解决思路与落地方式**：
  1. 在 `DistillationProgressBar.tsx` 认知骨架抽屉中，为所有分组标题补充精确总数标记（如 `已核验知识边界卡片（12）`）；
  2. 保持默认展示前 6 张（陷阱 5 条 / 诚实边界 4 条）的清爽高度，超过默认数量时在分组下方渲染一键切换按钮「`展开全部（还有 N 张，共 M 张）` / `收起（仅显示前 6 张）`」（同步补齐 `distillationProgress.module.css` 精致胶囊按钮样式与 `en-US.json` 国际化文案）；
  3. 新增 `DistillationUpgradeBanner.test.tsx` 专项单测验证 12 张卡默认展示 6 张、一键展开全部 12 张及一键收起回 6 张，Vitest 与 `tsc --noEmit` 均全绿通过。
- **宣传 / 复盘亮点**：
  - 「蒸馏成果看得清、不刷屏也不藏卡」：认知骨架抽屉默认清爽展示前 6 张核心知识卡并标明总数，一键即可展开查看全部蒸馏卡片，既不把页面拉太长，也不再让人误以为少了卡片。

---

## 2026-12-31 支持教练 AI 批量改期重排已有任务并自动同步每日计划（修复跨零点时区漏查与单条受限）

- **发现来源**：真实使用反馈（用户在 12 月 31 日凌晨把第 3 章拆成 10 项清单后，希望改为分三天学完、分别安排到 12 月 31 日 / 1 月 1 日 / 1 月 2 日，但教练回复「不能直接改已有任务的计划日期」）。
- **问题现象（用户痛点）**：
  1. **教练以为自己不能改已有任务的计划日期**：用户把一整章先排到同一天后，想改成 3 天拆分学习时，教练不敢调用工具，只能口头建议用户手动逐条去改日期；
  2. **跨零点（北京时间 00:00–08:00）查不到刚创建的今日任务**：`get_today_tasks` 返回空列表；
  3. **待办较多时新任务被静默截断**：`get_goals_and_plans` 只取前 12 条待办，刚建好的 10 条清单可能根本不在返回列表里；
  4. **旧版 `update_task` 仅改单条且不同步每日计划文档**：不仅一次只能改 1 条（挪 6 条要弹 6 张确认卡），而且只改了 `Task.planned_date`，不会同步把每日计划 Markdown（`DailyPlan`）里的勾选条目从旧日期挪到新日期。
- **真实根因**：
  1. `tool_registry.py` 中 `UpdateTaskArguments` 仅声明单条 `task_id` 与易产生歧义的 `due_date`（描述写作“截止日期”而非“计划日期 `planned_date`”），且缺少批量 `tasks` 列表，`_CONTEXTUAL_TOOL_HINTS` 也未覆盖「分三天学完 / 改一下计划 / 挪到明天」等重排表达；
  2. `coach_tools.py` 未独立接管 `get_today_tasks`，回退到了 `ChatAgent._get_today_tasks` 的 `utc_today()`（凌晨 UTC 慢一天）且条数上限仅 10 条；`get_goals_and_plans` 硬截断 `.limit(12)`；
  3. `coach_omniscient_tools.py` 的 `execute_update_task` 只更新了 `tasks` 表，没有联动迁移 `daily_plans` 表中的 `<!-- task:ID:vN -->` 关联行；
  4. 前端 `ActionDraftCards.tsx` 的 `update_task` 卡片仅支持渲染单条任务和 `due_date`。
- **解决思路与落地方式**：
  1. **升级 `update_task` 支持 `planned_date` 与单卡批量改期**（`tool_registry.py`、`coach_drafts.py`、`coach_omniscient_tools.py`）：
     - 保留单条调用与 `due_date` 完全向后兼容，新增清晰的 `planned_date` 字段与批量 `tasks`（最多 30 项，兼容 `updates` 别名）模式，一次生成单张确认卡、一键确认全部落盘；
     - `create_action_draft` 服务端自动补全每条任务的原名称（`current_title`）与原计划日期（`from_date`），预览卡直观展示「任务名 · 原日期 → 新日期」；
     - `execute_update_task` 全量校验归属权与「已完成任务严禁篡改」原子红线后，自动同步所有受影响日期的 `DailyPlan` Markdown 文档（从原日期移除关联任务行、写入目标日期计划并记录 `DailyPlanRevision`）；
  2. **修复时区与截断盲区**（`coach_tools.py`、`tool_registry.py`）：
     - `coach_tools.py` 独立实现 `get_today_tasks`，统一按用户本地时区 `user_today` 查询并支持指定 `date` 与最高 50 条返回；
     - `get_goals_and_plans` 扩容至 50 条待办且优先返回今日及未来待办，确保新拆任务稳定可见；
     - 扩展 `_CONTEXTUAL_TOOL_HINTS` 并将 `update_task` 置顶，说「分三天学完 / 改一下计划 / 挪到明天」首轮即直出工具；
  3. **升级前端草稿卡展示**（`frontend/src/features/coach/ActionDraftCards.tsx`）：支持批量调整列表预览（原日期 → 目标日期箭头胶囊）、一键确认及确认后直达 `/plans` 查看多日计划；
  4. 新增全链路后端与前端单测（10 任务一键拆 3 天并验证 3 天 `DailyPlan` 同步、已完成任务原子拒改、前端批量草稿卡渲染与跳转），后端 91 passed + 前端 18 passed + `tsc --noEmit` 0 报错。
- **宣传 / 复盘亮点**：
  - 「计划随时重排，一键同步全盘」：临时想把一天的重任务拆成 3 天、或把今天没空做的清单顺延到明后天？直接一句话告诉教练，一张确认卡就能批量调整多达 30 项任务的计划日期，系统自动把今日清单和每日计划文档一起挪好，彻底告别手动逐条改日期。

---

## 2026-12-31 全量清理残余正则误杀与工具参数硬限制：精准敏感词、锚定否定词、放宽标量与条数上限

- **发现来源**：产品主理人要求全量巡检（继前期移除写入前置正则拦截与对话快捷短路后，对全库进行二次拉网排查，彻底清零残余正则误判与过紧硬上限）。
- **问题现象（用户痛点）**：
  1. **正常学科名词和复习安排被误判为「隐私敏感信息」**：例如学习「政治/思政期末、考研政治、密码学对称/公钥密码、OAuth 身份认证、财务会计、国民收入」或安排「元旦回家陪家人休息」，即使明确要求教练记住，也会因敏感词子串命中被强行卡在「待确认」，并阻止记忆整理；
  2. **中文复合词里的「别」和倒置的「只用」被当成否定指令**：说「特别记住」「分别记录」「分别写入日程」「识别问题」「区别图表」「分别给出解法」「只用图解讲一下」「只用动画演示一下」，会被未锚定的 `别` 或写反的 `只用` 命中否定正则，导致静默丢记忆、禁画图/禁教具、误判不让出题或只给提示；
  3. **明确要调工具的话术被对话策略误降级**：说「直接帮我记住……」「直接把计划写进日程」「先不学新内容了，帮我存笔记」，因命中 `direct_style`/`stop` 被归为受限的 `answer_directly`/`pause`，导致提示词组装器裁掉全部工具策略模块；
  4. **工具参数校验对模型常见格式过严且上限偏紧**：`ToolArguments` 开启 `strict=True` 导致模型输出 `"47"`、`30.0`、`"true"`、`2026-1-6`、大写方案编号 `A` 或 `task_type="study"` 时整次工具调用直接失败；方案短标题 20 字、目标任务 12 条、每日待办 12 条、新建笔记 8000 字等上限在真实期末多天规划场景下极易触顶报错。
- **真实根因**：
  1. `conversation_digest_service.py`（`_SENSITIVE`）与 `memory_compaction_service.py`（`_SENSITIVE_RE`）采用宽泛裸词子串匹配，未区分真实隐私凭据与学科/日程词；
  2. `conversation_digest_service.py`（`_NO_MEMORY`）、`explanation_scope.py`（`_NO_VISUAL`、`_NOT_SHORT`）、`teaching_demo.py`（`_SKIP`、`_DECLINED_SUBJECT`）、`learning_intent.py`（`_NO_QUIZ_RE`、`_NEGATION`、`_WITHHOLD_SOLUTION`）、`agent_service.py`（`_WRITE_VETO`、`_EXPLICIT_DRAFT_VETO`）多处把裸字 `别` 当否定前缀，且 `_NO_VISUAL` 把 `只用` 误放进禁图分支；
  3. `chat.py` 的 `_lesson_turn_policy` 与 `_infer_turn_teaching_move` 未在 `direct_style`/`stop` 降级分支检查显式操作意图（`_OTHER_OPERATION`）；
  4. `tool_registry.py` 缺少无损标量与 ISO 日期/枚举归一化，`agent_service.py` 执行切片同步硬截断在 12 条与 8000 字。
- **解决思路与落地方式**：
  1. **精准化敏感记忆识别**（`conversation_digest_service.py`、`memory_compaction_service.py`）：统一封装 `is_sensitive_memory_text()`，剥离学科/技术/正常日程中性词组后再检测真实隐私、心理医疗、财务与凭据 Token，做到学术内容直记不误拦、真实秘密与焦虑/病史/银行卡仍严密保护；
  2. **全库修复 6 处未锚定「别」与倒置「只用」正则**（`explanation_scope.py`、`teaching_demo.py`、`learning_intent.py`、`conversation_digest_service.py`、`agent_service.py`）：统一使用负向前后瞻锚定中文否定词 `别`，并将 `只用` 从禁图前缀移除；
  3. **显式工具操作不降级为受限策略**（`chat.py`）：`_lesson_turn_policy` 与 `_infer_turn_teaching_move` 在识别到 `_OTHER_OPERATION` 时不再降级为 `answer_directly`/`pause`，完整保留工具策略模块与上下文；
  4. **保持 `extra="forbid"` 安全底线的同时做无损参数兼容与合理扩容**（`tool_registry.py`、`agent_service.py`）：在 `ToolArguments` 基类支持整数字串/整数浮点/布尔字串无损转换（严禁 `bool` 转 `int` 或注入额外字段），统一支持非零填充/斜杠/时间戳日期归一化、`PlanOptionArgs` 大写 key 与默认推荐项、`DraftTask` 常见类型别名，并将方案标题/摘要放宽至 60/500 字、目标任务 30 条、每日待办 24 条、复习卡 20 张、新建笔记 20000 字与 12 标签（前后端执行切片同步对齐）；
  5. 新增 35 项专项回归测试 `backend/tests/test_regex_and_hard_limit_audit_regressions.py`，联动既有 16 个核心测试套件共 412 项用例全部通过。
- **宣传 / 复盘亮点**：
  - 「真正读懂中文语境的 AI 学习教练」：全量清零 6 处中文复合词否定误杀与学科词敏感误判，聊政治/思政、密码学、财务会计、说“特别记住”“只用图解”不再莫名其妙被系统拦截；
  - 「全模型友好、长计划不截断」：65 个内置工具全面兼容主流 API 与本地自部署模型的常见参数格式，单次可稳定生成多达 30 条拆解微任务与 2 万字长复习笔记，同时完整守住租户隔离与防字段注入安全底线。

---

## 2026-12-31 统一题目蒸馏与考点索引底座：纯试卷蒸馏 0 Token 直写通用考点索引（消除双花钱）

- **发现来源**：产品主理人深度架构复盘（指出“知识点与题目可以分轨蒸馏、但考点索引应当直接复用蒸馏底座，不应让试卷白白重复扫两遍”）。
- **问题现象（用户痛点）**：
  1. **纯试卷/真题此前存在“双蒸”浪费**：`run_exam_distillation()` 已经调用大模型逐题分析了每道题的 `target_concept / given / missing / trap`，却只写进了老表 `MaterialDistillation(scope="exam")`，未同步投影到通用考点索引表 `QuestionAnalysis(tier="tier1_scan")`；导致后台静默轻扫在试卷刚蒸完后立刻又调一次大模型重扫整卷；
  2. **重扫同步可能误覆用户纠错与保留题标记**：`sync_material_question_sources()` 在同版本重建时直接覆盖 `official_answer / answer_origin / usability_level`。
- **真实根因**：
  1. `exam_distillation_service.py` 在大模型调用前过早同步 Tier-0 并立即入队 `qtier1` 任务，且持久化完 `MaterialDistillation(scope="exam")` 后缺少向 `QuestionAnalysis(tier="tier1_scan")` 的 0 Token 投影步骤；
  2. `question_distillation_service.py` 的后台自动发现器未检查是否有进行中的 `exam_distill` 任务或可 0 Token 投影的存量试卷蒸馏。
- **解决思路与落地方式**：
  1. **双轨分蒸 + 统一底座 0 Token 投影**（`backend/app/services/exam_distillation_service.py`、`backend/app/services/question_distillation_service.py`）：
     - 教材/讲义继续由 `partition_textbook_content()` 将正文与课后习题干净分轨（正文蒸知识卡、课后题后台静默建考点索引，互不重叠）；
     - 扩展试卷蒸馏 `ExamItemAnalysisSchema`（兼容老字段，可选直出 `structural_signature / key_condition / novel_vs_sibling`），并在试卷蒸馏落盘后直接调用 `project_exam_playbook_to_tier1()`，按题号与题干双校验（支持跨大题重复题号 `1` / `1_11` 与子问 `15(1)`）**0 Token 直写 `QuestionAnalysis(tier="tier1_scan")`**，自动供高频考法图谱、专项练题、章节测验与 AI 教练通用；
     - 只有极少数未匹配上的漏网题才会排队走后台静默补扫，若全部覆盖则直接完结待扫任务、零额外大模型调用；
  2. **存量老试卷 0 Token 自动回填 & 竞态防护**：
     - 后台发现器与执行器自动避让运行中的 `exam_distill` 任务，并在调用大模型前优先 0 Token 从已有 `MaterialDistillation(scope="exam")` 回填；
  3. **纠错与保留题写保护**（`backend/app/services/question_source_service.py`）：
     - 同步题源时严格保留用户手工纠正答案（`answer_origin="user_corrected"`）、争议标记与 `reserved` 考核保留锁，绝不覆盖。
- **宣传 / 复盘亮点**：教材正文与习题、真题试卷彻底实现“分轨蒸馏、统一底座”——试卷蒸馏完 0 额外 Token 自动点亮全套高频考法图谱与精准抽题索引，既省一半 Token 又全静默零打扰。

---

## 2026-12-30 题源考点索引（Tier-1 轻扫）全面静默后台化，移除页面「一键轻扫 / 待轻扫」技术按钮

- **发现来源**：真实用户反馈（用户在阅读资料页面看到「待轻扫 N 题 / 一键轻扫」按钮，第一眼误解为“一键清扫”，不理解这是什么内部工序，指出建立考点索引应该静默后台完成、直接让用户享受出题与考法图谱成果，而不应暴露给用户手动点击）。
- **问题现象（用户痛点）**：
  1. **内部工程概念泄露到主阅读界面**：资料阅读器与工作台章节列表上长期挂着「待轻扫 N 题」「一键轻扫」「题源 N · 已轻扫 N」「同步」「重扫」等偏内部流程的按钮，普通用户一头雾水甚至误以为是删除/清理操作；
  2. **Tier-1 考点轻扫此前只有手动入口**：虽然章节、整书和试卷蒸馏完成后会自动提取 Tier-0 题目原件，但后续给题目打考点标签（Tier-1）从未接入后台静默队列，导致资料一直停留在「待轻扫」状态，逼着用户自己点按钮。
- **真实根因**：
  1. `run_tier1_question_scan()` 此前仅挂在手工触发接口 `POST /api/question-distillation/materials/{id}/sync` 上，未封装为后台静默 `AgentJob` 并注册到 `coach_idle_digest_worker.py`；
  2. `MaterialReader.tsx` 与 `MaterialWorkspacePanel.tsx` 直接把 `<QuestionDistillationPill />` 挂载在资料头部与章节条上暴露给最终用户。
- **解决思路与落地方式**：
  1. **全链路静默后台考点索引**（`backend/app/services/question_distillation_service.py`、`agent_job_recovery_service.py`、`coach_idle_digest_worker.py`、`material_distillation_service.py`、`exam_distillation_service.py`、`targeted_practice_service.py`）：
     - 新增 `enqueue_tier1_question_scan()` 与 `run_due_tier1_question_scans()`（任务类型 `question_distill / tier1_scan`），接入后台 `coach_idle_digest_worker` 定时轮询、租约超时恢复与退避防抖，且严守零 DB 锁调用 LLM、JSON 安全落盘；
     - 在章节/整书蒸馏、试卷蒸馏及「从资料出题」冷启动同步完 Tier-0 题源后自动入队并唤醒后台扫描；同时内置历史未建索引题源的静默发现补扫（带失败冷却防死循环），老资料也会在后台自动补齐考点标签；
     - 保持该任务对顶部蒸馏进度条完全透明静默，不干扰用户界面。
  2. **移除前端手工技术按钮，只交付成果**（`frontend/src/features/materials/MaterialReader.tsx`、`MaterialWorkspacePanel.tsx`）：
     - 从资料阅读器头部、章节定位栏及全书导图工作台彻底移除 `<QuestionDistillationPill />`（同步省去页面加载时一次冗余请求），用户不再面对「一键轻扫 / 待轻扫」，直接在「从资料出题」、高频考法图谱、章节测验与 AI 教练精准抽题中无感享用已建好的考点索引成果。
- **宣传 / 复盘亮点**：上传试卷、真题集或带习题教材后，系统现已全自动在后台静默建立每道题的考点与题型索引——彻底告别「一键轻扫 / 同步题源」等让人摸不着头脑的技术按钮，打开就能直接精准出题、看高频考法图谱，真正做到“工序藏在后台，成果直达眼前”。

---

## 2026-12-30 修复概念审核异常卡死 `running`（`datetime` 错位解包 `StatementError`）与批量新上传蒸馏总进度缩水（`0/15 -> 0/14`）

- **发现来源**：真实用户反馈（① 深度社区用户通过源码与日志核对，精准定位 `concept_ai_triage_service.py` 在 Phase 2 超时/异常路径上触发 `StatementError` 导致 `concept_triage` 任务永久卡死在 `running`；② 另一位用户一次性上传 28 份新资料时发现顶部总进度显示为 `全库升级总进度 · 总 0/15`，每完成一篇分子不变、分母反而在缩小）。
- **问题现象（用户痛点）**：
  1. **概念审核超时后任务永久卡死在 `running`**：当云端推理模型偶发 `TimeoutError` 或接口异常时，`concept_triage` 写入结果瞬间抛 `StatementError` 回滚，任务卡死在运行态；同时后台 Worker 日志只打印异常类名，排查困难；
  2. **批量上传 28 份新资料，完成一篇总进度不是 `1/28` 而是分母缩水 `0/15 -> 0/14`**：新上传资料被混进「全库升级总进度」统计，且每完成一个就从分母里消失，用户永远看到 `已完成 0/N`，体感非常反直觉；
  3. **重试历史失败蒸馏任务时把前一天旧任务拖进当天波次**：复用旧 `same_key_job` 时未刷新 `created_at`，导致统计窗口向前牵连历史已完成任务。
- **真实根因**：
  1. `silent_ai_policy.get_active_ai_config_state(db, uid)` 返回的是 `tuple[str | None, datetime | None]`（`(fingerprint, updated_at)`），而 `concept_ai_triage_service.py` 误解包为 `has_cfg, cfg_fp = ...`，导致 `cfg_fp` 实际拿到了 `datetime` 对象；正常路径未写入 `provider_fingerprint` 未暴露，一旦 Phase 2 超时/异常写入 `"provider_fingerprint": cfg_fp`，SQLAlchemy 序列化 `AgentJob.result`（JSON 列）即抛 `StatementError` 回滚，同时 `is_silent_agent_in_backoff()` 也错传了 `config_fingerprint` 且漏传 `config_updated_at`（历史单测桩函数亦按错误签名 `(True, "fp")` mock 掩盖了该问题）；
  2. 旧版全局状态未将“普通批量新上传蒸馏”与“旧版升级重蒸”分离，且未按连续上传波次保留同批次已完成任务；
  3. `queue_*_distillation()` 在复用历史 `same_key_job` 重试时沿用了首次创建的旧 `created_at`。
- **解决思路与落地方式**：
  1. **修复解包签名、补齐退避参数并加固概念审核落盘**（`backend/app/services/concept_ai_triage_service.py`、`backend/app/services/coach_idle_digest_worker.py`）：
     - 修正两处 `get_active_ai_config_state()` 解包为 `cfg_fp, cfg_updated = ...` / `if not cfg_fp:`，并为 `is_silent_agent_in_backoff()` 补全 `config_updated_at=cfg_updated`；
     - 为 `run_due_concept_triages()` 增加兜底 `try/except Exception`（放行 `CancelledError`）与 `json.loads(json.dumps(outcome, default=str, ensure_ascii=False))` JSON 安全规整，杜绝任何序列化异常导致事务回滚卡死 `running`；
     - Worker 静默蒸馏捕获异常时同步输出 `safe_exception_summary()` 与堆栈 `exc_info=True`，方便快速排障；同步修正单测中的 mock 签名并新增 Phase 2 超时回归测试；
  2. **普通批量新上传专属不缩水波次进度 `batch_progress` 与复用时间刷新**（`backend/app/services/material_distillation_service.py`、`exam_distillation_service.py`、`folder_distillation_service.py`、`frontend/src/features/materials/DistillationProgressBar.tsx`、`materialApi.ts`、`en-US.json`）：
     - 复用历史 `same_key_job` 重排时重置 `created_at = current`，隔离跨天历史波次；
     - 后端全局状态新增 `batch_progress` 字段，对非升级类活跃蒸馏任务按 5 分钟连续上传波次向前回溯统计同批 `completed + running + pending + failed`，确保 28 份新上传始终稳定展示 `1/28 -> 13/28 -> 28/28` 绝不缩水；
     - 前端资料库顶部药丸在普通批量蒸馏期间自动切换为「`蒸馏 13/28` / `后台蒸馏总进度`」（与旧版「全库升级总进度」清晰区分），内置可拖拽 1–10 并发调节条并在整批完成后自动刷新与弹出完成提示。
- **宣传 / 复盘亮点**：一次上传几十份学习资料时，顶部进度条现已精准实时跳动 `1/28 → 13/28 → 28/28`（不再“做完一个总数少一个”），并支持随时拖拽调节 1–10 并发；同时修复了概念审核在云端模型超时后偶发卡死在运行中的底层 Bug，后台任务队列更稳、更透明。

---

## 2026-12-30 全面清除教练链路硬编码正则拦截与兜底短路，实现 AI 语义直存知识点/长期记忆与全工具 Schema 内联

- **发现来源**：真实用户反馈（用户让 AI 学习教练结合高数/思政期末资料与个人时间表拆分每日 Todo 并保存长期记忆，系统连续报错参数格式校验失败、长期记忆 `ValueError` 执行失败、以及“写入请求尚未获得明确确认”，用户误以为学习助手没有权限写入日程和记忆；进一步按用户要求全库彻查并移除所有自然语言正则拦截与正则兜底短路）。
- **问题现象（用户痛点）**：
  1. **日程/待办死活写不进去，像没权限一样**：用户明明已经说了「把该添加到日程的 以最小可行做动拆分做成每日todo」并重试「再试一次」，系统却提示「写入请求尚未获得明确确认」直接拒执行；甚至连 AI 自己教用户回复的「确认把今晚两条高数待办写入日程」也过不了拦截；
  2. **明确要求记住信息或知识点时，要么报错要么还要二次确认**：多轮聊完后要求「把该记忆的记忆」或「记住刚才讲的洛必达法则条件」，旧正则要求句首口令 + 当轮用户逐字原话，`remember` 连续 6 次全部 `ValueError`；即便改成降级确认，用户明确要求记住的东西也无需再多点一遍确认；
  3. **规划方案与待办工具反复参数校验报错、耗时超 1 分钟**：模型在调用 `propose_study_plan`、`add_daily_plan_items`、`create_goal_tasks` 时连续 8 次触发 `ValidationError`，只能盲猜字段结构；
  4. **全库隐蔽正则短路、工具裁剪与误杀陷阱**：
     - 普通聊天撞上 `记住：` / `记笔记：` / `查笔记：` / `联网搜索：` / `把 X 加入今天计划` / `画导图` / `出一道题` / `改路线` 会被 `requested_action` 前置正则截胡并吐死板模板，主教练 AI 压根看不到消息；
     - 用户说「好累啊」「今天有点累」「先休息一下」会被 `_STOP_RE/_TIRED_RE` 触发 `pause` 直接跳过大模型吐冷冰冰的「好，今天先停在这里。」；
     - 提问带「为什么/解释一下/没听懂/我自己试试」会被 `explanation_only` / `_SELF_DIRECTED` 静默剥离记忆、日程、笔记、外部 MCP 等全部工具；
     - `_NO_VISUAL` 存在正则反转 Bug，「只用图解讲一下」「怎么识别图中的临界点」反而屏蔽了画图与交互卡片技能；
     - `allows_roadmap_draft` 会因消息含问号、换行或「建议/或者」静默删除 `prepare_roadmap_changes`；`question_limit=1` 会在教练出 2–5 道题卡时直接运行时报错拦截。
- **真实根因**：
  1. 历史架构为了兼容极早期无工具调用能力的纯文本模型，在 `chat_delivery.py`、`chat.py`、`chat_tool_dispatch.py`、`tool_registry.py`、`coach_drafts.py`、`coach_remember.py` 多层叠加了自然语言正则前置截胡、正向白名单门禁和工具静默剥离；
  2. `coach_remember.py` 既用正则判断记忆意图，又只核验 `role == 'user'` 单轮原文，导致教练刚讲过的知识点或跨轮汇总都无法通过；
  3. `tool_registry.py` 与 `codecs/gemini.py` 直接透出 Pydantic 的 `$defs`/`$ref`，经 Responses/Gemini 中转网关时 `$defs` 易被丢弃，全库 13 个嵌套工具（含 `propose_study_plan`、`add_daily_plan_items`、`create_goal_tasks`）在模型侧退化为空壳数组，且 `turn_runtime.py` 报错丢掉了嵌套字段路径；
  4. `chat_delivery.py:delivery_events` 仅在旧 `requested_action` 路径下才重放 `draft_created` / `memory_created` 事件，导致原生工具生成的草案和记忆在断线重连重放时漏发。
- **解决思路与落地方式**：
  1. **`remember` 彻底去正则，由教练 AI 语义判断并支持知识点与个人信息直接写入生效**（`coach_remember.py`、`tool_registry.py`、`conversation_digest_service.py`、`chat_tool_dispatch.py`）：
     - 彻底移除 `coach_remember.py` 中所有意图正则；为 `RememberArguments` 增加 `user_explicitly_requested: bool = True` 并在工具定义与系统提示明确规则：由教练 AI 结合上下文语义判断（绝不因用户顺口提到「记忆」二字误触），用户明确要求记住时设 `true` **直接写入生效（`auto_remembered` / `confirmed`，无需二次确认）**，主动建议则设 `false` 进入待确认；
     - 将对话来源核验扩展到近 24 条 `user + assistant` 对话消息（提取命中子句作证据摘录），让用户要求记住「教练刚讲过的知识点/公式」或「跨轮整理的时间表」都能直接落库，同时仍严格拦截无中生有的模型幻觉、跨用户越权、敏感/锁定冲突记忆及已拒绝键复活；
  2. **彻底清除档位 A + 档位 B 全部自然语言正则短路、兜底与工具裁剪**（`chat_delivery.py`、`chat.py`、`chat_tool_dispatch.py`、`tool_registry.py`、`coach_drafts.py`）：
     - `requested_action()` 彻底清空所有基于聊天正文的正则截胡（记忆/笔记/计划/任务/搜索/路线/导图/出题），**仅保留显式前端按钮 `body.action == 'mindmap'`**；同步删除 `fallback_search_action_args`、`deferred_card`、`question_intent` 前置劫持及 `pause` 冷冰冰跳过大模型的短路；
     - `lesson_tools()` 与 `coach_tools_for_skill()` 移除 `pause` / `self_directed` / `explanation_only` / `allow_questions` / `block_questions` / `answer_directly` / `demonstration` / `suppresses_visual` / `allows_roadmap_draft` 等全部自然语言正则工具裁剪，**仅保留服务端安全边界**（`independent_check` 正式复测、`resume_source_turn_id` 恢复模式、用户联网开关与 Skill 权限隔离），并取消 `question_limit=1` 硬限，为 `/quiz` 预置 `present_question_set`；
     - `coach_drafts.py` 移除所有正则拦截，20 个写草案工具统一收口为「教练 AI 语义决定出待确认草案卡 → 用户点确认落库」；
     - 修复 `delivery_events(..., include_tool_artifacts=True)`，让原生工具生成的待确认草案与记忆在 SSE 断线重放时也能完整恢复；
  3. **全库 65 个工具递归内联 `$defs`/`$ref` + 安全嵌套路径报错 + 高频参数容错**（`tool_registry.py`、`codecs/gemini.py`、`turn_runtime.py`）：
     - 4 种协议下发工具 Schema 递归展开零 `$ref`/`$defs`；`ValidationError` 仅基于 Schema 输出安全嵌套路径与允许字段名；`DraftTask` 兼容纯字符串与 `estimated_minutes` 耗时字段，`PlanOptionArgs` 兼容 `title → label` 与 `kind` 自动推断。
- **宣传 / 复盘亮点**：AI 学习教练全面迈入「纯语义原生驱动」，彻底告别一切死板正则截胡与关键词误杀——用户明确要求记住的考试日程、学习习惯甚至教练刚讲完的核心知识点，一句话直接写入长期记忆即刻生效、不用多点一遍确认；累了说句「好累啊」也能收到真正有温度的回复而非冰冷模板；全库 65 个工具完成嵌套 Schema 全内联，官方与各类自部署/中转 API 一次直出不卡壳。

---

## 2026-12-30 修复 48 万字超长单文档在百万上下文模型下整篇直传触发 120s 超时及升级失败静默回弹

- **发现来源**：站长实测反馈（`wlohf` 账号点击顶栏「升级 1 · 阅读（~34.4 万 Token）」后转圈约 2 分钟，随后无任何提示又弹回原升级窗口）。
- **问题现象（用户痛点）**：
  1. **超长无分章整书（48 万字 / ~28.8 万 Token）反复超时失败**：点击「一键全部重蒸」后后台始终在 `120.1s` 处触发 `TimeoutError`（已连续失败 9 次），永远升不到 v2；
  2. **升级失败后前端“哑巴回弹”**：任务失败后弹窗与气泡没有任何报错提示，直接默默变回「升级 1 · 一键全部重蒸」，用户完全看不出发生了什么。
- **真实根因**：
  1. `_distill_text_segments()` 此前仅在正文 Token 数超过模型完整物理上下文窗口时才触发 Map-Reduce 分段；面对 50 万～100 万上下文窗口的云端大模型，`48 万字（28.8 万 Token）` 被判定为“塞得下”，于是**完全未分段（`segments=1`）**，整本 10 章书一次性塞进单次非流式 API 请求，既吃不到 5 路并发加速，又必定超过 `120s` 超时红线；
  2. `resolve_silent_timeout()` 对云端推理/思考模型（如 `gemini-4-neon-xhigh`、`o3`、`deepseek-reasoner`）同样按普通模型限制在 `120s`，复杂文档极易撞上超时；
  3. `get_legacy_distillation_upgrade_status()` 与 `DistillationUpgradeBanner.tsx` 未透出近期升级失败原因，也未在从「升级中」失败回落时弹错误 Toast。
- **解决思路与落地方式**：
  1. **超长整文强制智能分段并行**：为单次蒸馏 Map 分段设定合理上限 `MAX_SINGLE_DISTILLATION_SEGMENT_TOKENS = 24,000`（约 3.2～3.8 万中文字符，并将 `MAX_DISTILLATION_SEGMENTS` 提升至 `24`），且分段器优先在 Markdown 一/二级标题（`# 第 X 章`）处自然切分；48 万字整书现自动切为 ~12 个章节级分段并按用户并发数（默认 5 路、最高 10 路）并行蒸馏，单段偶发抖动自动轻量重试 1 次，且全库升级进度条同步吃进实时已完成分段比例；
  2. **云端推理模型超时宽限**：`resolve_silent_timeout()` 识别具备思考/推理特征的云端模型时自动放宽单段超时至 `240s`（普通云端模型保持 `120s`，本地模型保持 `420s`）；
  3. **升级失败原因显性化**：全局升级状态接口新增 `recent_failed_count` 与大白话 `last_failure_reason`，前端在升级异常终止时立即弹出错误 Toast，并在升级浮层内展示醒目红框提示失败原因。
- **宣传 / 复盘亮点**：几十万字的整本电子书/长 HTML 现已自动按章节标题切段并多路并行蒸馏，彻底告别单次超大请求 120 秒超时死循环；任何偶发接口异常也会用大白话直接亮明原因，再也不“转完白忙活”。

---

## 2026-12-30 蒸馏全链路提速：默认 5 并发（桌面/云端统一）、分段并行与蒸馏中可拖拽 1–10 并发调节条

- **发现来源**：真实用户反馈（多位用户反馈教材与长课件知识蒸馏速度偏慢，且希望在蒸馏进行中能直观按需拖动调节并发速度）。
- **问题现象（用户痛点）**：
  1. **桌面客户端与云端默认并发偏低**：桌面端 SQLite 此前被人为降频到 `2` 并发、Web 端仅 `3` 并发，多章课件需要等待较长时间；
  2. **后台错峰延迟与全局上限白白浪费并发**：自动入队剩余章节带有 `30–60 秒` 起始延迟与每节 `15 秒` 人工错峰，且后台调度器全局上限卡死在 `6`，用户把并发调高也无法真正满速；
  3. **超长章节 / 单篇分段串行且进度不动**：触发 Map-Reduce 分段时逐段串行调用大模型，耗时成倍增加且缺少分段进度反馈；
  4. **调节并发入口藏在设置深处**：蒸馏过程中无法随手加速或限流。
- **真实根因**：`silent_ai_policy.py` 对 SQLite 施加了 `min(2, default_cloud)` 降频；`queue_book_background_chapters` 及多处调用方自带 `12–15s` 逐节错峰；`run_due_chapter_distillations` 的 `global_cap` 与 `CoachIdleDigestWorker` 的 `ch_batch_limit` 仅按旧默认 `3 × 2 = 6` 计算；`_distill_text_segments()` 用 `for` 循环串行调用各分段且未回写分段进度。
- **解决思路与落地方式**：
  1. **桌面端与云端默认并发统一升级至 `5`，可调范围扩展至 `1–10`**：更新 `SILENT_DISTILLATION_MAX_CONCURRENCY = 5`（上限 `10`），移除 SQLite 降频（模型 I/O 全程零锁），本地 Ollama 自动模式仍默认 `1` 防爆显存并允许手动拖高至 `10`；同步更新后端设置 API 与「设置 → AI 模型配置」；
  2. **全面解除隐性限速**：消除后台入队人工逐节错峰（`stagger_seconds=0`、`initial_delay_seconds=2~3s`）；`run_due_chapter_distillations` 每波实时重读用户并发数（拖动滑块下一波立刻生效）并解锁 `global_cap` 与每轮批处理上限至 `20`，确保选 `10` 并发真实 10 路并行；
  3. **超长分段并行化 + 实时分段进度**：`_distill_text_segments()` 改为 `asyncio.Semaphore` 并发执行并按原顺序无损归并，实时将 `segments_done / segments_total` 写回任务状态，长单篇/长章节进度实时可见；
  4. **蒸馏进行中弹出 macOS 液态玻璃可拖拽并发条形框**：在 `BookDistillationBar`（活跃蒸馏期间自动展开、支持点顶栏「并发 N」胶囊收起/展开）及全库升级浮层内新增 `1–10` 并发滑块条（默认 `5`、带快捷刻度与一键恢复默认），拖拽松手即时保存并在下一波生效。
- **宣传 / 复盘亮点**：知识蒸馏默认全平台提速至 5 并发，消除隐性错峰并支持超长章节多分段并行；蒸馏进行中自动弹出液态玻璃可拖拽并发条（1–10 路随拖随调、下一波立刻生效），慢网求稳还是满速冲刺一滑搞定。

---

## 2026-12-30 修复客户端知识蒸馏进度条倒退（29% → 26%）、队列退回后停滞与新资料误标「升级中」

- **发现来源**：真实用户反馈（桌面端用户截图反馈：新导入的 115 页《时间序列分析》课件蒸馏到 `2/7 节` 时进度先显示 `29%`，随后倒退回 `26%` 且状态从「正在蒸馏」退回「后台蒸馏排队中（队列 5 节）」后不再推进，同时新资料还误显示「升级蒸馏中 / 升级排队中」）。
- **问题现象（用户痛点）**：
  1. **进度条往回退**：已完成节数始终是 `2/7 节`，进度数字却从 `29%` 掉回 `26%`，让用户怀疑已蒸完的内容丢失或程序出错；
  2. **退回排队后「一动不动」且无解释、无重试入口**：运行中的分节退回队列后界面只冷冰冰显示「后台蒸馏排队中（队列 5 节）」，既看不到是否触发了报错冷却，也点不了重试，甚至可能卡死长达 12 小时；
  3. **当天新上传的资料误标成「升级中」**：明明是首次蒸馏新资料，顶部按钮和状态徽标却一直显示「升级中 29% / 升级蒸馏中 / 升级排队中」。
- **真实根因**：
  1. **进度虚高加分回落**：`material_distillation_service.py` 计算多节进度时在基础值 `round((2/7) * 90) = 26%` 上临时叠加了 `run_bump = +3%`（`< 3` 节甚至 `+15%`），总纲与升级波次也对 `running` 状态叠加临时加分；只要运行态任务回落到 `pending` 或处于波次切换间隙，加分瞬间消失，进度直接倒退；
  2. **三条并发卡死链路**：
     - 一次章节失败会同时写入审计行 `distill_chapter_run` 和更新队列行 `distill_chapter` 两条 `failed` 记录，`silent_ai_policy.py:is_silent_agent_in_backoff()` 未排除成对队列壳行，导致 **1 次失败被双记为连续失败 2 次**，且缺少冷却半开探测期，在 12 小时窗口内反复推迟形成假死；
     - 长章节多段 Map-Reduce 期间无租约心跳续期，超时 9 分钟后会被 `AgentJobRecoveryWorker` 强行把仍在运行的任务重置回 `pending`（立刻触发 `29% → 26%` 并卡住单循环调度器），且回收后未主动唤醒调度器、错峰延迟还会让调度器盲睡 60 秒；
     - 手动重试 `priority=0` 的已推迟任务时因 `prev_prio == 0` 跳过重置 `scheduled_for`，且被推迟队列隐藏了真实原因并关闭了 `can_trigger`；
  3. **升级判定未过滤常规任务**：`_collect_legacy_upgrade_plan()` 将用户所有普通 `pending/running` 蒸馏任务都计入 `queued_or_running_count`，导致全新 `v2` 资料也被标成 `is_upgrading = True`。
- **解决思路与落地方式**：
  1. **进度严格单调不回退**：后端多节进度与升级波次进度彻底移除临时虚高加分，只按真实已完成节数与已落盘总纲里程碑计算；前端 `DistillationProgressBar.tsx` 增设活跃周期单调高水位保护，杜绝任何瞬时轮询抖动造成数字倒退；
  2. **打通退避双记、12 小时死锁与长章节断租**：
     - `is_silent_agent_in_backoff()` 排除已有独立 `*_run` 审计行的队列壳行，并引入 `15 分钟` 熔断半开冷却期，接口恢复后自动续跑；
     - 蒸馏执行器增加租约心跳续期（`renew_distillation_job_lease`）与未捕获异常兜底，长章节不再被误回收；桌面单进程 SQLite 启动时立即回收上次关闭残留的孤儿 `running` 任务，重启客户端 2 秒内即可续跑而不再干等 9 分钟；`AgentJobRecoveryWorker` 回收过期蒸馏任务后立即唤醒 `CoachIdleDigestWorker`；调度器按波次重查到期任务并按最早待执行时间动态缩短睡眠（退避零产出时不触发空转），告别错峰盲睡 60 秒；
     - 队列进入退避/限额/无模型暂停态时，接口诚实返回中文原因、预计自动续跑时间与 `can_trigger = True`，前端展示「立即重试」按钮；手动重试立即将 `scheduled_for` 拉回当前时间并允许绕过退避做一次探测；
  3. **精准区分旧版升级与新资料蒸馏**：`_collect_legacy_upgrade_plan()` 仅统计匹配旧版待升级条目或携带升级标记的任务，新资料恢复清晰准确的「蒸馏中 / 排队中」文案。
- **宣传 / 复盘亮点**：知识蒸馏进度条现已做到前后端双保险「只进不退」，长章节自动心跳续租不丢任务，偶发接口抖动 15 分钟自动探测恢复并支持一键「立即重试」，告别进度倒退、静默假死与新资料误标「升级中」。

---

## 2026-12-30 修复资料库顶栏「蒸馏引擎升级」浮层被拉满全屏高度及底部大面积留白

- **发现来源**：站长实操截图反馈（点击资料库顶栏「升级 2」胶囊弹出的「蒸馏引擎升级」浮层从顶部一直拉到屏幕最底部，按钮下方出现大面积空白，且背景文字略微透出影响阅读）。
- **问题现象（用户痛点）**：
  1. **浮层纵向拉长到屏幕底部、下半截全空**：虽然浮层内只有统计格、2 条预览文档和底部操作按钮，但弹窗框体一直延伸到视口底部上方约 `10px`；
  2. **浮层背景偏透、层叠优先级被拉低**：底层正文标题与侧栏标签文字透过浮层显得杂乱，且弹出动画方向从底部而非顶栏胶囊向下展开。
- **真实根因**：`frontend/src/features/materials/distillationProgress.module.css` 中，`.upgradeHeaderPopover`（原第 712 行）声明在 `.upgradePopover`（第 957 行）**之前**且选择器权重相同（`(0, 1, 0)`），导致后声明的 `.upgradePopover` 把 `bottom: auto` 覆盖成 `bottom: 0.625rem`、`position: fixed` 覆盖成 `absolute`、`z-index` 从 `65`（`--mx-z-dropdown`）降级到 `28`（`--mx-z-popover`），并覆盖了展开原点与动画；配合内联 `top: popoverPos.top`，浮层被 `top` + `bottom` 同时锚定而强行拉伸至整个视口高度。同时 `@media (max-width: 820px)` 规则也未排除顶栏浮层。
- **解决思路与落地方式**：
  1. 将 `.upgradePopover.upgradeHeaderPopover` 移至 `.upgradePopover` 与媒体查询之后并提升权重（`(0, 2, 0)`），锁定 `position: fixed`、`right: auto`、`bottom: auto`、`height: auto`、`max-height: calc(100dvh - 4.5rem)`、`overflow-y: auto` 与 `z-index: var(--mx-z-dropdown)`，恢复 `top left` 展开原点与向下入场弹簧动画；
  2. 将 `@media (max-width: 820px)` 限定为 `.upgradePopover:not(.upgradeHeaderPopover)`，避免窄屏重新覆盖顶栏浮层位置；
  3. 浮层背景由 `--mx-glass-thick` 提亮至 `--mx-glass-crisp`（浅色 `0.95` / 深色 `0.94`），保留毛玻璃质感同时消除底部文字透出干扰。
- **宣传 / 复盘亮点**：资料库顶栏「蒸馏引擎升级」浮层现已紧凑贴合内容高度、从胶囊下方干脆弹出，玻璃底色更通透清晰，告别全屏拉长留白。

---

## 2026-12-30 发布 v2.5.4：三层蒸馏模式、Distillation v2 统一底座与 README / 版本清单同步

- **发现来源**：站长发布确认（确认最新三层蒸馏模式与线上 `2ba36705` 一致后，同步更新 GitHub、中英文 README 与 Release 版本号）。
- **问题现象（用户痛点）**：
  1. 最新 15 个 Distillation v2 / 三层蒸馏提交虽已部署线上，但尚未打标发布新版本（`APP_VERSION` 与桌面端/镜像清单仍停留在 `2.5.3`）；
  2. `README.md` / `README.en.md` 的发布链接、迁移脚本数量（旧写 `110` 版，实际已有 `117` 版迁移）与顶栏升级胶囊、`本篇 / 分节` 去歧义文案等最新体验尚未同步更新。
- **真实根因**：`v2.5.3` 发布后连续迭代了三层渐进式题目蒸馏、P1 教学闭环、Distillation v2 无损长文与统一底座、知识星图净化与 UI 精简，尚未执行版本递增和发布元数据更新。
- **解决思路与落地方式**：
  1. 核对所有本地分支均早于 `maieutor-main`（最近的其他备份分支停留在 `2026-12-17`），确认无需反向合并旧分支；
  2. 按三段式 SemVer 补丁序列从 `2.5.3` 递增至 **`2.5.4`**，同步更新 `.env.example`、`backend/app/__init__.py`、`backend/app/config.py`、`frontend/package.json` & lockfile、`desktop/package.json` & lockfile、`docker-compose.prebuilt.yml`、`release-manifest/latest.json`，并新增 `release-notes-v2.5.4.md`；
  3. 更新 `README.md` 与 `README.en.md`：切至 `v2.5.4` 下载/发布说明链接、补齐三层蒸馏漏斗（Tier 0 → Tier 1 → Tier 2）与顶栏胶囊/单篇文案最新表述、修复迁移数量为 `117` 版；
  4. 通过 `python3 scripts/release_preflight.py --version 2.5.4 --release` 与 `git diff --check`，提交并打 tag `v2.5.4` 推送至 GitHub `wlohf/Maieutor`（同步触发 GHCR 预构建镜像与 Windows 桌面端 `.exe` 发布流水线），并重建线上生产容器至最新 40 位 commit SHA。
- **宣传 / 复盘亮点**：正式发布 **Maieutor v2.5.4**——三层渐进式题目蒸馏 + 无损长文蒸馏引擎 v2（一次蒸馏零额外 Token 同时喂饱主教练、思维导图与三层干净知识星图）全平台同步上线，Web / Docker / Windows 桌面端可一键升级。

---

## 2026-12-29 全库升级入口上移至资料库顶栏 + 单篇蒸馏告别「全书」歧义文案

- **发现来源**：站长实操体验反馈（① 放在侧栏最底部的「蒸馏可升级」入口位置较怪且不易发现，但全库批量重蒸的总进度依然有查看价值；② 打开单个多节 Markdown 文档如《02-第02章-上下文工程》时，进度卡片和按钮写着「整本书知识蒸馏进度 / 开始全书蒸馏」，让人误以为会去蒸整个文件夹或整个资料库）。
- **问题现象（用户痛点）**：
  1. **入口隐藏在侧栏最底端、视觉割裂**：用户进资料库第一眼看左上角「资料库 151」，不容易注意到挂在「我的笔记」最下面的卡片；而如果在左下角挂大进度条，又会和正文区的单篇百分比视觉打架；
  2. **「全书蒸馏」文案产生严重范围歧义**：只要单份文档内包含多个二级标题分节，卡片就一律显示「整本书知识蒸馏进度」「0/9 章」「开始全书蒸馏」，用户分不清到底只蒸当前这一份文档，还是要蒸整个文件夹/资料库。
- **解决思路与落地方式**：
  1. **将「升级入口 + 全库总进度」收拢为资料库顶栏精简胶囊 + Portal 液态玻璃浮层**：
     - 直接嵌入左上角 `资料库 151` 标题行右侧（零额外占位）：待升级时显示精巧暖金胶囊 `升级 N`，升级进行中无缝变为紧凑计数胶囊 `总 X/Y`（用篇数而非百分比，与正文区的单篇 `55%` 彻底区分）；
     - 点击胶囊通过 `createPortal` 向下弹出半透明毛玻璃浮层（不受侧栏 `overflow` 裁剪），待升级时看预估 Token 与明细并「一键全部重蒸」，升级中清晰展示「全库升级总进度」进度条、已完成/进行中/排队数与当前处理篇名。
  2. **统一单文档蒸馏文案为「本篇 / 分节」**：
     - 前后端联动把单份文档进度标题、按钮与状态语从「整本书 / 全书 / 章」统一改为「本篇知识蒸馏进度」「0/9 节」「蒸馏本篇 / 补全其余分节」「本篇总纲」，明确界定作用域仅限当前这一篇文档（整文件夹操作仍归属「文件夹跨篇知识蒸馏」）。
- **宣传 / 复盘亮点**：资料库顶栏一眼即可发起全库一键重蒸与随时点开看总进度，单篇/文件夹/全库三层作用域文案彻底清晰无歧义。

---

## 2026-12-29 精简蒸馏升级进度呈现：移除左下角重复进度坞，全屏只保留一处进度展示

- **发现来源**：站长实操反馈（截图显示蒸馏升级时，正文区显示单篇 `升级中 55%`，左下角侧栏同时显示整库波次 `蒸馏升级中 80%`，两处百分比口径不同容易造成困惑，希望去掉左下角重复进度展示，保留正文区一处即可）。
- **问题现象（用户痛点）**：同一屏幕同时出现两个进度条且数字不一致（整库已完成波次占比 80% vs 当前单篇阶段进度 55%），不仅视觉信息重复，还会让用户误以为进度展示出错。
- **真实根因**：`DistillationUpgradeBanner` 的 `sidebar-dock` 在升级进行中同时渲染了整库波次进度条，与正文区的单篇蒸馏进度卡片/胶囊发生口径冲突与信息冗余。
- **解决思路与落地方式**：
  - `sidebar-dock` 仅在「有旧版资料待升级且当前未在升级」时安静充当入口（查看预估 Token、一键全部重蒸）；
  - 一旦升级开始，左下角侧栏坞自动隐藏，不再展示第二条进度条（保留后台静默轮询，升级完成后自动刷新正文与星图并轻提示）；全屏统一只保留正文区的单处进度展示。
- **宣传 / 复盘亮点**：界面进一步做减法，消除“双进度条数字打架”的视觉干扰，阅读区聚焦单一清晰的进度反馈。

---

## 2026-12-29 修复知识星图「全部星图」筛选胶囊悬停变白导致文字看不清

- **发现来源**：站长实操体验反馈（鼠标悬停在已选中的「全部星图」按钮上时，按钮背景瞬间变浅灰/发白，白色文字几乎完全看不清）。
- **问题现象（用户痛点）**：知识星图左上角筛选胶囊处于激活态（炭墨底 + 白字）时，鼠标移上去背景反而被淡化为近白色，形成“白字配浅灰底”的低对比度故障，视觉闪烁且看不清字。
- **真实根因**：`frontend/src/features/graph/graph.module.css` 中 `.focusChip:hover:not(:disabled)` 的 CSS 选择器权重为 `(0, 3, 0)`，高于激活态 `.focusChip[aria-pressed='true']` 的 `(0, 2, 0)`，导致悬停时用浅色 `var(--mx-hover)` 覆盖了炭墨背景 `var(--mx-ink)`，却保留了白字 `var(--mx-on-ink)`。
- **解决思路与落地方式**：将普通悬停规则限定为 `.focusChip:hover:not(:disabled):not([aria-pressed='true'])`，并为 `全部星图 / 薄弱 / 待确认` 三种激活态补充专属高对比度悬停态（`--mx-ink-hover` 等），悬停已选胶囊不再变白也不抖动。
- **宣传 / 复盘亮点**：彻底修掉知识星图筛选按钮悬停“白底白字”反差失真问题，深浅色主题下交互反馈都保持克制、稳定、高对比度。

---

## 2026-12-29 蒸馏升级实时进度、防重复点击锁止与侧栏液态玻璃活动坞重构

- **发现来源**：站长实操体验反馈（① 点击单篇资料「升级此资料」后，虽然左下角提示已入队，但进度卡片仍死显示 `已完成 100%` 且「升级此资料」按钮可反复点击，用户既看不到实时进度又担心连点浪费 Token；② 此前放在资料库顶部的全宽通栏升级条横跨左右两栏，中间拉出大片空白，整体观感突兀）。
- **问题现象（用户痛点）**：
  1. **单篇升级黑盒化、误以为没点上**：点击「升级此资料」后进度条原地不动、旧版 `100%` 纹丝未动，用户极易重复点击，既困惑又担心多花 Token；
  2. **整库批量升级看不到波次进度**：点击「一键全部重蒸」后只显示静态「重蒸排队中…」，看不到完成了多少篇、当前正在升级哪一篇、切走页面会不会中断；
  3. **顶部全宽横幅破坏双栏阅读沉浸感**：横跨「资料库侧栏 + 正文阅读区」的全宽长条在大屏下显得松散突兀，挤压首屏纵向阅读空间。
- **真实根因**：
  1. **后端进度计算优先级倒置**：`get_material_distillation_progress()` 先判断旧版 `v1` 落盘记录为 `auto_verified` 直接返回 `completed / 100%`，把正在排队的 `pending` 和运行中的 `running` 升级任务全部遮盖掉了；
  2. **全局升级状态接口缺少波次进度字段，前端点击后未乐观锁止按钮**：`get_legacy_distillation_upgrade_status()` 此前仅返回总待升级数与总排队数，缺少 `upgrade_percent`、已完成数、当前处理标题；前端点击单篇「升级此资料」后未立刻切换为锁止状态；
  3. **布局容器强行包在双栏顶层**：此前用 `upgradePageHost` 把横幅顶在整个资料库双栏上方。
- **解决思路与落地方式**：
  1. **后端实时优先级与防重去重闭环**：
     - 修正 `material_distillation_service.py` 中 4 种蒸馏范围（单章 / 全书汇聚 / 试卷 / 单篇文档）的进度优先级：凡有活跃的 `running` 任务、或针对旧版 `v1`/显式 `force=True` 的新建 `pending` 升级任务，优先展示 `queued`（附前方排队位次 `queue_position`）与 `running` 实时百分比，同时下发 `is_upgrading=True` 与 `can_trigger=False`；
     - 升级状态接口新增波次级实时进度字段（`is_upgrading`、`running_count`、`queued_count`、`upgrade_completed_jobs`、`upgrade_total_jobs`、`upgrade_percent`、`current_upgrading_titles`、`recently_completed_count`），触发接口返回 `already_queued_jobs` 明确告知已在队列中、绝不重复建单扣 Token。
  2. **单篇卡片与顶部胶囊防连点 + 3 秒自动轮询**：
     - 点击「升级此资料」瞬间乐观锁止按钮并切为「正在加入后台升级队列… / 升级排队中」只读状态条，随即切入后端真实排队位次与实时进度条；顶部胶囊同步显示「升级排队中 / 升级中 XX%」并隐藏「可升级」徽标；升级完成后自动刷新认知骨架、导图与知识星图。
  3. **原生 macOS 风格「侧栏底部活动坞 + 液态玻璃浮层」替代全宽顶栏**：
     - 彻底移除顶部通栏与外层包裹，恢复资料库左右双栏通顶满高视野；
     - 在左侧资料库底端嵌入紧凑活动坞：待升级时安静显示 `蒸馏可升级 · N 份 · 预估约 X Token`，升级中无缝变为带微光进度条与当前处理标题的实时状态坞，完成后显示柔和绿标提示；
     - 点击活动坞向右侧柔和弹出半透明液态玻璃浮层（毛玻璃 + `0.5px` 细线 + 顶部高光），集中呈现待升级资料明细、预估 Token、手动修改保护说明与锁止态进度详情，离开页面照常后台运行。
- **宣传 / 复盘亮点**：资料库界面告别突兀的“公告横幅”，升级为原生桌面端质感的侧栏液态玻璃活动坞；单篇与整库升级全程实时可见进度与排队位次，点击即锁止防误触、后端严格去重不浪费一分钱 Token。

---

## 2026-12-29 全站克制文案瘦身：移除“产品说明书式”页头长副标题与内部技术黑话标签

- **发现来源**：站长实操体验自查（截图反馈 `长期记忆` 页头长段功能说明与 `v7 · 已自动注入教练` 这类内部技术胶囊显得啰嗦且有工程黑话感，希望系统整体减少此类冗余描述）。
- **问题现象（用户痛点）**：多个核心页面顶部带有大段解释“系统原理”的副标题（如长期记忆、学习 DNA、学习报告、掌握度、复习、进度引擎），以及像 `v7 · 已自动注入教练` 这种暴露内部版本号与提示词注入术语的状态胶囊，干扰视觉聚焦、拉低产品克制感。
- **真实根因**：早期功能迭代时习惯在页面头部堆砌自解释型文案与内部运行状态标签，未从普通学习者“少即是多”的阅读视角做减法。
- **解决思路与落地方式**：
  - 彻底移除 `长期记忆`、`学习 DNA`、`学习报告`、`掌握度`、`复习`、`进度引擎` 页头的长篇说明书式副标题，仅在有动态数量时保留极简实时计数（如 `已记住 22 条`）；
  - 移除 `LearnerDnaCard.tsx` 与 `LearnerDnaPage.tsx` 就绪态的 `vX · 已自动注入教练` 技术黑话胶囊（仅在后台正在提纯/排队时显示轻提示）；
  - 同步把 `GraphInspector.tsx` 待确认节点的两行长解释压精成一句 `自动抽取，待确认`。
- **宣传 / 复盘亮点**：界面全面告别“产品说明书式废话”和工程师黑话，打开就是清晰的数据与行动本身，清爽克制、不打扰思考。

---

## 2026-12-29 蒸馏引擎 v2 统一底座：思维导图零额外 Token 升级 + 知识星图三层去正则重构 + 明面删除入口

- **发现来源**：站长实操排查与架构共创（发现旧版知识星图靠正则硬扒 `# 标题 / 冒号 / 括号` 导致数千条非知识点垃圾、事后 AI 筛查只看碎片导致边界飘忽、已确认节点删除入口藏在折叠菜单里太隐蔽，且现有默认思维导图纯抄章节目录太死板）。
- **问题现象（用户痛点）**：
  1. **三套结构各自为政，星图垃圾成堆**：资料上传时靠粗暴正则把标题、冒号前缀、括号词甚至代码变量全倒进星图，事后再花 Token 擦屁股；
  2. **默认思维导图太像“换了个画法的目录”**：单章/全书/文件夹导图没有复用已经蒸好的 v2 深度认知骨架，看不到核心机制、直觉与边界；
  3. **AI 确认完不满意的节点难删**：节点变成「已确认」后，原来显眼的「不是知识点」按钮消失，「删除概念」藏在默认折叠的「概念管理」里，用户误以为不能删。
- **真实根因**：
  1. 蒸馏引擎 v2 已经通读全文并产出了高纯度概念卡、直觉、前提、边界与全书心智模型，但下游的思维导图构建器与知识星图同步链路仍停留在旧版纯目录拼接与正文正则抓取阶段，未共享蒸馏底座；
  2. `GraphInspector.tsx` 未给 `confirmed` 状态提供明面的拒绝/删除快捷操作。
- **解决思路与落地方式**（详见 [`2026-12-29-distillation-v2-mindmap-and-3tier-concept-graph.md`](2026-12-29-distillation-v2-mindmap-and-3tier-concept-graph.md)）：
  1. **蒸馏 v2 零额外 Token 驱动三类思维导图（单章 / 全书 / 文件夹）**：
     - 纯程序将 `MaterialDistillation` 渲染为带「核心概念 → 直觉 / 前提 / 边界」和「核心心智模型 / 跨资料核心脉络」的 Mermaid 导图；
     - 严格遵守优先级：**用户手改/教练定稿导图永远锁死不覆盖 > 蒸馏认知导图 > 清洗后的目录骨架兜底**；单章学习页 `ChapterFocusHero` 同步支持蒸馏导图无缝展示。
  2. **知识星图「三层合体」并彻底关停粗暴正文正则**：
     - 蒸馏落盘即零额外 Token 同步高纯度知识点（自动剥离编号、拆英文别名、填大白话释义、按前提和全书脉络连边，且永久记住用户点过「不是知识点」的节点绝不复活）；
     - 未蒸馏的多章教材不再盲扒正文冒号/括号/代码块，改由过滤后的章节大纲与已定稿导图轻量补全；错题/记忆卡/对话实战知识点继续自动回流。
  3. **前端明面删除与来源标识**：
     - 已确认节点详情卡明面直接展示克制的「不是知识点」与「删除概念」按钮，并标注「来自蒸馏 / 来自导图 / 手动添加」；全书与文件夹导图顶部新增轻量的「基于蒸馏底座 / 蒸馏 + 章节骨架」来源标签。
- **宣传 / 复盘亮点**：
  - **一次蒸馏，一鱼三吃（0 额外 Token）**：v2 蒸馏读懂教材一次，自动同时喂饱「主教练教学」「有血有肉的思维导图」和「干净连线的知识星图」，不再花冤枉钱也不再抄死目录；
  - **星图告别垃圾词，不满意一键移出永不复出**：关停笨正则盲扒源头，已确认节点明面就能一点移出或删除，且记住你的拒绝决定绝不反弹。

---

## 2026-12-29 知识星图「一键筛查」后台持久化进度 + 「1 层 2 层 3 层」闪动死循环 Bug 修复

- **发现来源**：站长实操自查（知识星图点击「AI 智能筛查」时既看不到剩余进度也不敢离开页面，同时右上角「1 层 2 层 3 层」反复高速跳动、左下角反复报「概念不存在」，待确认列表里还出现横向滚动条与「检验重点 / 本章小结 / 思考题 / 模块练习与验收 / 阅读定位 / 下一模块 / 书籍对照」等栏目词）。
- **问题现象（用户痛点）**：
  1. **一键筛查干等黑盒、不能切页**：以前点击「AI 智能筛查」是浏览器同步死等长请求，既不知道一共要筛多少批、还要等多久，也不知道离开页面后会不会中断；
  2. **右上角「1 层 2 层 3 层」高频闪动 + 反复弹「概念不存在」**：当节点超过 600 个且之前点中过的某个待确认节点被筛查清理后，右上角局部层级切换条疯狂闪现跳动，体验非常刺眼；
  3. **栏目脏词漏网与弹窗横向滚动条**：待确认列表里仍夹杂教材导航/练习类标题（如「检验重点」「本章小结」「思考题」「模块练习与验收」「阅读定位」「下一模块」「书籍对照」），且较长标题撑出难看的横向滚动条。
- **真实根因**：
  1. **前端同步阻塞 + 缺少进度持久化状态机**：`POST /api/concepts/ai-triage` 此前直接在 HTTP 请求内串行跑 LLM 批次，刷新或切页后前端无从恢复进度，也没有每批回写百分比和预计耗时；
  2. **URL 选中态未清理触发 `global ↔ local` 乒乓死循环**：`GraphPage.tsx` 在全局截断态（>600 节点）下发现 URL 中的 `concept` 不在当前节点集时，会自动切 `mode=local`（挂载 `1 层 2 层 3 层`）；随后局部图谱请求该已被清理的节点返回 404「概念不存在」，错误处理只清空了 `mode` 却**漏清 `concept`**，导致下一帧立刻重新切回 `local` 形成死循环（同时 `BatchCleanupPopover` 清理完成后 `invalidateQueries` 误传了嵌套数组 `[GRAPH_QUERY_ROOT]`）；
  3. **规则遗漏导航/练习词与列表容器缺少横向裁剪**。
- **解决思路与落地方式**（详见 [`2026-12-29-distillation-v2-upgrade-banner-and-graph-hygiene.md`](2026-12-29-distillation-v2-upgrade-banner-and-graph-hygiene.md) 第四节）：
  1. **后台持久化筛查 + 逐批实时进度 + 随时可停（零数据库迁移）**：
     - 复用 `AgentJob` 新增 `POST /api/concepts/ai-triage/start`、`GET /api/concepts/ai-triage/status`、`POST /api/concepts/ai-triage/cancel`；
     - 点击开始 0.2 秒内先 0 Token 扫掉明显非知识点，随后由服务器后台 Worker 分批跑语义评审，每完成一批实时落盘百分比、已处理数、批次数、预计剩余秒数并自动续租租约；超过单任务批次上限会自动接力续航；
     - 前端暖纸风格进度卡片明确告知**「离开此页或关闭窗口也会在后台继续运行」**，提供进度条、预计剩余时间、实时战果统计与「停止」按钮；离开星图再回来会自动接上进度，且顶部按钮实时展示 `AI 筛查中 XX%` 并逐批自动刷新星图。
  2. **彻底终结「1 层 2 层 3 层」闪动与多余滚动条**：
     - 局部图谱加载报错时同步清空 `mode` 与失效 `concept`，对同选中节点加单次防抖与去重提示（404 清理场景不再刷屏红框报错），顺手修复 `[GRAPH_QUERY_ROOT]` 缓存失效 Key Bug；
     - 补齐 `overflow-x: hidden` 与单行省略样式并统一替换残留非 `--mx-*` 样式变量；
     - 同步把「检验重点」「本章小结」「思考题」「模块练习与验收」「阅读定位」「下一模块」「书籍对照」等栏目词纳入 `is_valid_concept_candidate`（零误杀「验收测试」等真实术语）。
- **宣传 / 复盘亮点**：
  - **知识星图 AI 筛查正式告别死等**：点完一键筛查就能安心切去学习或看资料，服务器后台自动分批清理、实时显示进度条与预计剩余时间、随时可点「停止」，回来就能直接看到干净的星图；
  - **顺滑无抖动的千级节点星图体验**：彻底消除大星图清理节点时右上角层级条高频闪动与报错循环，长名称列表也清爽无横向滚动条。

---

## 2026-12-29 蒸馏引擎 v2 透明升级提醒（含 Token 预估与一键重蒸）+ 知识星图 v2 非知识点深度净化

- **发现来源**：
  - **（A）蒸馏升级提醒与 Token 预估**：用户真实反馈 + 站长决策（新版无损蒸馏引擎上线后，明确“绝不背着用户悄悄重蒸烧额度，要透明告知可升级旧资料与预估 Token，把选择权交还给用户”）；
  - **（B）知识星图非知识点残留**：站长线上自查 + 用户反馈（在真实技术笔记与资料导入后，星图待确认列表仍混入「面试补充与自测」「维护已上线的 Agent」等伪概念）。
- **问题现象（用户痛点）**：
  1. **（A）旧版蒸馏升级不透明、怕偷偷烧钱**：2026-12-28 蒸馏引擎升级为无损长文 Map-Reduce 与主线动机骨架后，老用户此前按旧版 `v1` 蒸过的资料仍留在库里——后台静默全量重跑会悄悄花掉大笔 API Token，不提醒又会让老用户一直用着旧版切片效果、且心里没数升级到底要花多少额度；
  2. **（B）知识星图里仍有「一看就不是知识点」的脏节点**：打开知识星图时，仍能看到诸如「面试补充与自测」这类文档栏目/自测模板标题、「维护已上线的 Agent」这类动词开头的干活清单短语，以及代码关键字和长句子碎片，既挡视线又要靠手工挨个点拒绝。
- **真实根因**：
  1. **（A）缺少版本升级感知、本地预算评估与可控触发闭环**：`EXTRACTOR_VERSION` 此前停留在 `v1`，系统缺少扫描存量旧版记录、纯本地估算重蒸 Token 消耗以及由用户确认后触发一键/单份 `v2` 重蒸的接口与暖纸提示横幅；
  2. **（B）规则盲区 + 裁判负例偏宽 + 打开星图未自动快筛旧账**：`concept_graph_service.py` 的 `is_valid_concept_candidate` 未拦截面试/自测元标题、动宾工程操作短语、代码关键字及长陈述句碎片；`concept_ai_triage_service.py` 的 AI 语义裁判提示词对栏目与行动任务类负例界定不够坚决；历史存量 `pending` 脏节点在用户打开知识星图时未自动做 0 Token 规则清扫，且 Stage A 易受单批上限截断。
- **解决思路与落地方式**（详见 [`2026-12-29-distillation-v2-upgrade-banner-and-graph-hygiene.md`](2026-12-29-distillation-v2-upgrade-banner-and-graph-hygiene.md)）：
  1. **（A）蒸馏引擎升级至 `v2` + 透明 Token 预估 + 一键/单份重蒸（绝不偷跑、绝不盖手改）**：
     - 升级 `EXTRACTOR_VERSION = "v2"`，全部读取链路 100% 向后兼容 `v1` 老数据，老资料照常可读不中断；
     - 新增 `GET /api/materials/distillation/upgrade-status`（纯本地 0 Token 扫描旧版资料并确定性估算输入/输出 Token 消耗）与 `POST /api/materials/distillation/upgrade-legacy`（支持一键全部升级或按单份资料升级，重蒸前保留上一版快照）；
     - 严格锁死两道红线：用户亲手修改确认过的 `human_confirmed` 知识卡与点过「不用此结果」的 `disabled` 资料一律跳过、永不覆盖也不复活烧额度；前端在资料区用克制的暖纸/炭墨横幅与单份轻入口透明展示预计 Token，由用户拍板。
  2. **（B）知识星图 v2 双阶段深度净化 + 打开即 0 Token 自动自洁**：
     - 加固 `is_valid_concept_candidate` 硬规则，系统性拦截「面试补充与自测」类元文档/自测标题、「维护已上线的 Agent」类动宾操作任务项、代码关键字及长陈述句碎片，同时精准保全真实学科与工程术语；
     - 强化 `concept_ai_triage_service.py` 的 LLM 裁判提示词负例定义，Stage A 支持对全量待确认池一次扫净；
     - 用户打开知识星图即自动触发 0 Token 规则清扫历史待确认脏节点（写入 `ConceptAuditEvent` 全程可追溯），并死守底线：**绝不误伤任何已确认（`confirmed`）的知识点**。
- **宣传 / 复盘亮点**：
  - **旧资料升级明码标价、绝不“偷偷替你花钱”**：蒸馏引擎大跨步升级到无损长文 v2 后，系统不会背着你静默重跑烧额度，而是清清楚楚列出哪几份老资料可升级、大概要花多少 Token，点一下就能一键全升或只升最核心的几本；你亲手改过的知识卡和手动停用的资料，系统一概不动；
  - **知识星图彻底告别“目录标题和干活清单”**：像「面试补充与自测」「维护已上线的 Agent」这类根本算不上知识点的伪节点，规则 + AI 双重守门彻底清场，打开星图瞬间零成本自动扫净历史脏节点，而且绝不碰你已经确认过的核心概念，越学星图越干净。

---

## 2026-12-29 用户手改防覆盖加固 + 学习 DNA 正向演进 + 三层蒸馏与目标调整接入主教练

- **发现来源**：站长深度系统审查（重点关切三件事：① 用户手动改过的学习 DNA 与资料蒸馏绝不能被后台静默刷新覆盖；② 学习画像必须能感知用户长期变好、主动撤掉已克服的老盲区；③ 补齐三层题目蒸馏、考法图谱、争议题纠错、资料蒸馏修订与目标本体调整在主教练中的最后几处读写盲区；同时暂不动存量 `EXTRACTOR_VERSION="v1"` 重蒸策略，留待与用户讨论后决策）。
- **问题现象（用户痛点）**：
  1. **手改成果有被静默覆盖的风险**：学习 DNA 虽记录了 `edited_by_user_at`，但后台自动刷新未按字段锁定用户手改项；资料/全书/单篇/文件夹/试卷的静默蒸馏落盘前也缺少对 `human_confirmed` 人工确认版的显式跳过门禁（单篇与全书重蒸还漏了上一版快照备份）；
  2. **学习画像只记“老错误”、没接“新进步”**：DNA 刷新快照未过滤已掌握（`mastered`）老错题，且完全未接入 `p1_behavior_coach_service`（习惯退役与自主支架）、`focus_endurance_service`（专注续航成长）及 `OutcomeRetest`（48h 独立复测通过），导致旧盲区容易长期滞留；
  3. **主教练与三层蒸馏之间仍有最后几处断连**：主教练读不到跨卷/跨练习册考法图谱和三层题源状态，也不能在对话里帮用户受控标记争议题/记录有效新解法、修订/回退/单章重蒸资料知识卡，或调整学习目标本体（如截止日期与状态）。
- **真实根因**：
  1. `learner_dna_distillation_service.py` 缺少 `user_edited_fields`/`user_edited_values` 细粒度锁定与落盘合并保护，`material_distillation_service.py` / `folder_distillation_service.py` / `exam_distillation_service.py` 缺少 `human_confirmed` 静默保护门禁；
  2. `_collect_learner_snapshot` 与 `SYSTEM_PROMPT` 未将已克服错题、独立复测通过、习惯退役与专注续航聚合为 `positive_growth_signals` 并要求主动移出已克服盲区；
  3. `coach_omniscient_tools.py`、`tool_registry.py`、`turn_runtime.py` 与前端 `ActionDraftCards.tsx` 尚未注册三层题源只读检视与 3 类受控写草案。
- **解决思路与落地方式**：
  1. **铁壁级手改防覆盖（详见 [`2026-12-29-dna-evolution-manual-edit-protection-and-coach-distillation-tools.md`](2026-12-29-dna-evolution-manual-edit-protection-and-coach-distillation-tools.md)）**：
     - `learner_dna_distillation_service.py` 细粒度记录用户手改叶子字段（含 `voice_and_boundaries` 子项）与手改值，后台自动刷新与默认刷新（`override_user_edits=False`）在写库事务内强制用 `_merge_preserving_user_edits` 锁留全部用户手改字段，同时支持 `revert_learner_dna` 无损还原；
     - 资料五类蒸馏写路径（章节 / 全书 / 单篇 / 文件夹 / 试卷）统一在调用模型前与落盘前双重拦截 `status="human_confirmed"` 的静默刷新（0 Token 消耗、100% 不覆盖），显式 `force=True` 重蒸前亦完整备份 `previous_payload_json`；
  2. **学习 DNA 真正的长期正向演进**：
     - 近 60 天错题自动分流为「未攻克错题」与「已掌握克服错题」，并只读接入 48h 独立复测通过记录、行为教练习惯退役与高自主阶段、专注续航成长三类正向证据；
     - 升级提炼提示词，明确要求对照正向证据主动摘掉已克服的旧盲区，并尊重 `user_locked_fields`；
  3. **三层蒸馏与目标调整原生融入主教练（渐进式披露，0 常驻膨胀）**：
     - 新增只读工具 `inspect_question_distillation`（支持 `pattern_map` / `sources` / `detail`，硬隔离 `reserved` 保留题防泄题，`independent_check` / `pause` 自动禁挂）；
     - 新增 3 类用户确认写草案：`update_material_distillation`（修订知识卡并锁定为 `human_confirmed` / 一键回退 / 单章显式重蒸）、`report_question_dispute`（标记坏题/记录新解法并自动撤回受污染错题）、`update_goal`（调整目标标题、截止日期、每周天数或状态，不动已完成任务历史）；
     - 前端 `chatApi.ts` 与 `ActionDraftCards.tsx` 同步 3 类暖纸风格确认卡与缓存联动刷新，零新增顶层入口。
- **宣传 / 复盘亮点**：
  - **你亲手改过的，AI 永远不会偷偷给你盖掉**：无论是在学习 DNA 里调好的沟通偏好，还是亲手修订确认过的资料知识卡，后台自动演进都会自动锁留手改字段、绝不静默覆盖，而且随时能一键回到上一版；
  - **学习画像真的会跟着你“一起变好”**：改掉的老毛病、已攻克的错题、48 小时独立通过的变式复测、越来越稳的专注续航，都会自动喂进学习 DNA，帮主教练及时把旧盲区摘掉、看见你的真实成长；
  - **聊一句就能查考法图谱、修知识卡、标争议题、调学习目标**：三层题目蒸馏与高频考法图谱直接接入主教练对话，发现某道题答案有坑或某章蒸馏漏了重点，当场一句话出确认卡就能修好并锁定，平时 0 菜单膨胀、按需秒唤出。

---

## 2026-12-29 主教练原生融合升级：双向 MCP Client + 渐隐支架与专注续航融入主教练 + 核心减负

- **发现来源**：站长深度产品复盘与架构对齐（明确“不给用户堆新入口、保留精心打磨的现有前端视觉样式、把能力真正融入主教练闭环”，补齐“启问主教练主动连接外部软件 MCP”的双向能力，保留并升维“精力 90%→80% 主动小憩保持 60% 以上高能区”的番茄钟续航理念，同时砍掉 `Knowledge Lab` / `/agent` 调试台与冗余后台轮询）。
- **问题现象（用户痛点）**：
  1. **MCP 此前只是单向通道**：外部工具（如 ChatGPT/Claude）能通过 MCP Server 连启问，但启问主教练无法主动连接并调用用户的外部软件 MCP（如 Obsidian、Notion、Anki、GitHub 等）；
  2. **最核心的行为教练与番茄钟续航记录未打通主对话**：`p1_behavior_coach_service`（五级渐隐支架 + 14 天跨任务行为观察）此前仅挂在题目蒸馏接口，主教练对话感知不到；用户在番茄钟里从单次 15 分钟成长为稳定 3~4 小时续航、主动小憩防透支的真实进步，主教练也看不到；
  3. **内部实验台与冗余后台循环增加干扰与负担**：`Knowledge Lab`、`/agent` 调试台与激励语录页分散注意力，且 `knowledge_extraction_worker` 与 `knowledge_projection_worker` 常驻空转增加数据库压力。
- **真实根因**：
  1. `backend/requirements.txt` 已内置 `mcp>=2,<3`，但缺少出站 MCP Client 服务、加密凭证存储与主教练工具分发挂钩；
  2. 缺少把 `p1_behavior_coach_service` 与 `Pomodoro`/`DailyStat` 续航趋势无黑话收敛进 `chat.py` 提示词装配的统一桥接层；
  3. `Knowledge Lab` 双后台 Worker 与历史内部调试入口未设默认关闭和收敛重定向。
- **解决思路与落地方式**：
  1. **主教练通用 MCP Client（零新顶层入口）**：
     - 后端新增 `ExternalMcpServer` 模型（迁移 `20261229_115_external_mcp_servers.py`）、`mcp_client_service.py` 与 `/api/connectors/mcp-servers` 路由，支持 Streamable HTTP / SSE 协议、SSRF 严格校验（`validate_ai_provider_url`）、Fernet 凭证加密（账号导出显式脱敏）、只读优先策略与结果防注入围栏（`wrap_untrusted_context`）；
     - 在 `chat.py` 与 `chat_tool_dispatch.py` 接入 `mcp__<slug>__<tool>` 动态工具分发，独立复测/暂停轮次硬隔离禁挂；前端直接内嵌在现有 `设置 → 已连接应用`（`ConnectionsSection.tsx` + `ExternalMcpServersSection.tsx`），零新增侧栏菜单。
  2. **五级渐隐支架 + 主动休息与专注续航静默融入主教练**：
     - 新增 `focus_endurance_service.py`（纯领域算法 + `Pomodoro`/`DailyStat` 读取，客观对比近 7 天与基线窗的单次专注时长、日均续航、主动小憩节律及超 90 分钟连轴硬撑风险，样本不足绝不臆造）与 `coach_behavior_bridge.py`（统一融合 `p1_behavior_coach_service` 渐隐支架与专注续航，彻底过滤内部术语且在独立复测期零注入）；
     - 正式接入 `chat.py` 流式与同步双链路；并在现有 `FocusCompletionDialog.tsx` 补一句克制的主动小憩回血提示（不改现有视觉样式、不新增页面）。
  3. **主线减负与冗余 Worker 默认收敛**：
     - `backend/app/config.py` 新增 `KNOWLEDGE_EXTRACTION_WORKER_ENABLED` / `KNOWLEDGE_PROJECTION_WORKER_ENABLED`（默认 `False`）并在 `main.py` 统一门控启动与健康检查；
     - 从命令面板与日常路由隐藏 `Knowledge Lab`、`/agent` 调试台（平滑重定向至 `/graph`、`/today`，保留 `?dev=1` 开发者入口）及设置中的激励语录栏与聊天顶栏人设切换，为后续插件市场留出清爽主干。
  4. **自动化验收**：后端 134 项关联测试（含新增 MCP Client、专注续航/行为桥、Alembic 115 迁移、账号导出/删除、提示词装配回归）全绿；前端 `tsc && vite build`、`css:audit`、`i18n-audit` 与全部关联 Vitest 测试全绿；`git diff --check` 0 尾随空格。
- **可直接用于宣传推广/发版总结的用户价值亮点**：
  - **「双向 MCP 正式闭环：主教练现在能直接连你的其他软件干活」**：不仅能让外部 AI 读启问，现在直接在「设置 → 已连接应用」填入任意 MCP 地址，启问主教练就能安全调用你的外部笔记、题库或代码工具，并默认开启只读保护与独立测验期防剧透隔离。
  - **「会看你精力续航与学习习惯的隐形教练」**：不增加一个多余按钮——主教练现在能真实记住你从每次专注 15 分钟成长到稳定高能 3 小时的进步，在你快透支前轻声提醒主动小憩回血，并随你越来越独立把做题提示一步步自动撤掉。
  - **「界面更轻、后台更静」**：下线内部调试台与冗余后台实验循环，把注意力完完整整还给学习本身。

---

## 2026-12-28 全面取消蒸馏与下游链路业务硬上限 + 直通模型真实输出能力 + 超窗口无损分层 Map-Reduce 归并（10 个后端服务彻底重构）

- **发现来源**：站长实测走查与第一性原理追问（先发现 3 个不同密度章节全被压成 5 张卡与 2,400 字，进一步指出“用户传多少就该正常蒸多少，全书/文件夹、心智模型、因果链、蒸馏查询、输出 Token 都不该设人为业务上限，以免长期积累大量资料后卡脖子”）。
- **问题现象（用户痛点）**：
  1. **章节卡片、全书心智模型与因果链存在多层写死条数天花板**：此前不仅有 2~5 条 / 4~8 个 / 5 卡 / 2,400 字硬切，放宽后的 16 卡 / 24 链 / 12 边界等仍属人为常数限制，厚重教材或跨年学科合集一旦超出就会静默丢弃模型已花钱生成出来的重点；
  2. **大部头教材与长期积累文件夹会被队列与 SQL 上限截断**：上传/进工作区传 `max_chapters=6`、后台队列与全书/工具查询存在 `.limit(24/64/80/120/200)`，书一厚、重蒸次数一多或文件夹资料积累到上百篇，后半本/旧资料就会静默失明；
  3. **超单次窗口的全书/文件夹汇总会丢弃尾部资料或直接切坏 JSON**：此前 `json.dumps(...)[:10000]` 直接切烂 JSON，即便改成单批裁剪也仍会丢掉超出窗口的尾部章节/文档；
  4. **蒸馏输出 Token 被业务层压小、下游消费多处硬切片**：云端默认 `silent_output_budget` 压到 4096（未吃满模型真实 `max_output_tokens`），且章节测验、变式反例、错因练习、章节聚焦、工作区路线与笔记诊断均存在各类固定字数/条数切片。
- **真实根因**：
  历史上把“防小窗口模型爆上下文”和“防模型抄目录”两类问题错误地用业务硬常数一刀切处理，既限制了大模型真实理解力，又给长期多学科重度学习埋下隐性天花板。
- **解决思路与落地方式**：
  1. **彻底取消业务条数、队列与查库硬上限（`material_distillation_service.py` + `folder_distillation_service.py` + `material_service.py` + `material_workspace_service.py`）**：
     - 取消章节卡片 `concepts`、前提/边界、全书/文件夹 `mental_models` / `concept_chain` / `honest_limits` 以及多段合并 `max_merged` 的所有条数硬上限（保留去重、去空与 Prompt 级“只提核心、合并同类项、绝不逐节抄目录”的质量约束）；
     - 取消 `queue_book_background_chapters` 默认章数限制（`max_chapters=None` 全本入队，并移除上传/工作区的 `max_chapters=6`）、取消 `queue_folder_distillation` 文档数上限、取消 `run_book_distillation` / `build_distilled_knowledge_index_hint` / `get_distilled_boundaries_for_topic` / `get_note_diagnosis_distillation_hints` / `execute_read_distilled_knowledge_tool` / `material_workspace_service` 的 `.limit(...)` 与切片上限。
  2. **蒸馏输出直通模型自身/用户配置的真实最大输出能力（`silent_ai_policy.py`）**：
     - `silent_output_budget` 与 `call_silent_chat` 新增 `use_full_provider_output=True`，所有蒸馏调用直接吃满 `provider.max_output_tokens`（不再人为压成 1800/3200/4096）；仅通过 `_clamp_output_to_physical_context` 在“输入 + 输出”真正超出物理上下文窗口时做防 HTTP 400 保护，正常模型写完合法 JSON 闭合 `}` 即自然停机，不浪费 Token。
  3. **全书/文件夹超窗口无损分层归并（`partition_json_items_lossless` + `synthesize_items_lossless`）**：
     - `_synthesis_json_char_budget` 取消 120k 人为封顶，完全按模型真实上下文窗口动态计算；
     - 装得下时单次调用直接合成（零额外开销）；当大型教材或百篇论文文件夹超过单次窗口时，自动按完整条目分批消化再递归归并（Hierarchical Map-Reduce），**零章节/零资料被丢弃**。
  4. **下游单章/单书消费链路全面改为无损完整读取**：
     - 同步解除 `format_chapter_distillation_for_prompt`、`chapter_focus_service.py`、`chapter_quiz_ai.py`、`chapter_quiz_service.py`、`question_variant_service.py`、`targeted_practice_service.py`、`material_workspace_service.py` 中对当前章/当前书蒸馏结果与正文的人为条数/字数切片。
  5. **自动化回归验收**：新增 22 卡/22 心智模型/35 因果链无上限、80 讲无损分批、25 篇多批 Map-Reduce 零遗漏归并、32k 原生输出直通与 8k 小窗口物理防 400 单测；**16 个后端关联测试套件 `174/174` 全通过**。
- **可直接用于宣传推广/发版总结的用户价值亮点**：
  - **「传多少蒸多少，绝不藏私砍重点」**：取消章节卡数、全书心智模型、因果链、文件夹资料数与输出 Token 的一切人为业务上限——薄章不硬凑、厚章不硬砍，30 讲教材与上百篇学科论文合集全部 100% 纳入视野。
  - **「超长合集自动无损分层归并」**：哪怕文件夹攒了几百篇资料超过单次上下文窗口，后台也会自动分批消化再全局归并，既不撑爆模型，也不悄悄扔掉后半批资料；同时直接释放你所选大模型的真实输出与上下文能力。

---

## 2026-12-28 全学段无年份题型图谱通用化 + 螺旋学习「读厚/读薄」升级 + 跨模型 3 评委双领域独立盲评（高数 + AI Agent 架构）

- **发现来源**：站长深度产品复盘（指出 P1-01 过度绑定“年份/真题”、要求验证蒸馏是否真正做到“先读厚再读薄、去照本宣科、贴合偏好、消灭三观送分选择题”，并提出由异源多子智能体独立盲评以避免同模型自产自销过拟合）。
- **问题现象（用户痛点）**：
  1. P1-01 年份正则会把 `小学数学2000题.pdf`、`英语必背2000词.pdf`、`第2010题` 误识别成“2000年/2010年真题”；无年份小学课后习题或练习册会显示别扭的 `暂无可比年份` 与 `已汇总 N 份真题`；
  2. 章节蒸馏缺少面向“讲透”的「问题起源」与「一句话直觉」字段，教练讲解和章节测验未按螺旋学习轮次（第 1 遍轻松搭骨架 → 第 2 轮串核心 → 第 3–4 轮深挖单条件翻转）动态调整负荷；
  3. 传统原文直灌出选择题极易出现“1 个三观最正答案 + 3 个离谱炮灰选项”的送分废题，且高难度数学单选若跳过双路盲答验重，容易暗藏“多选项同时成立”的逻辑漏洞。
- **真实根因**：
  1. `exam_pattern_map_service.py` 的 `_EXAM_YEAR_RE` 未排除数量词/题号语境，前端 `ExamPatternMapPanel.tsx` 未区分带年份真题集与无年份普通练习集；
  2. `material_distillation_service.py` / `teaching_policy_service.py` / `chapter_quiz_ai.py` / `prompt_assembler.py` / `question_variant_service.py` 缺少向后兼容的 `problem_motivation` + `core_intuition`、螺旋学习深度解析器与反三观送分/近邻机制干扰项铁律。
- **解决思路与落地方式**：
  1. **全学段通用化与年份防误匹配（`exam_pattern_map_service.py` + `ExamPatternMapPanel.tsx` + `FolderMindmapView.tsx`）**：年份范围收紧至 `1990–2035` 并排除 `题/道/词/字/页/分册/第/必背` 等非年份语境；新增 `has_year_dimension` / `collection_mode` / `total_practice_materials`；无年份资料彻底隐藏年份胶囊，自动切换为中性文案（`已汇总 N 份练习` / `练习题` / `导图 | 题型`），不再出现 `暂无可比年份` 或硬称 `真题`；
  2. **蒸馏「读厚/读薄」+ 螺旋三档深度 + 反三观送分铁律**：章节蒸馏新增向后兼容的 `problem_motivation`（问题起源，严禁编造名人八卦）与 `core_intuition`（一句话直觉，严禁照抄定义）；新增 `resolve_spiral_pass_stage`（`overview → core_connect → boundary_flip`，支持掌握度快进与用户随时覆盖，前台零内部术语）；全面写入反照本宣科、Pass 1 极短微例防抽象、反三观送分、防题干回声剧透、以及单选 Step 2 逐项（A/B/C/D）独立核验防多真选项；
  3. **跨模型 3 独立盲评子智能体双领域实测（云端 `gpt-6.1-sol` 生成，3 个物理盲化异源 Gemini 子智能体评测，X/Y 跨领域互换）**：
     - **读厚/读薄与贴合偏好教学盲评（评委 #3）**：升级蒸馏 Arm C 在**高数（`9.00` vs `6.75`）与工科 Agent 架构（`8.75` vs `6.75`）两个领域全面大胜**，Pass 1 篇幅精简 55–60%（1,289–1,622 字 vs 原文直灌 3,172–3,718 字逐节纲要），同时省去 **82.9%（高数）/ 49.9%（Agent）** 后续对话与出题 Token；
     - **未学路人盲答送分率（评委 #1）**：一眼靠三观/机械套公式送分题比例从原文直灌的 **87.5%（7/8）暴降至 25.0%（2/8）**；
     - **跨模型学科与近邻陷阱质检（评委 #2）**：工科 Agent 选择题 Arm C 以 **`8.67` vs `5.33` 碾压胜出**（近邻机制陷阱 `9 vs 4`、`Q2/Q3/Q4` 被评为 2×2 机制矩阵金标准）；同时跨模型质检在高数单次出题的 `Y:Q2` 中敏锐抓出 **1 例未走 Step 2 盲答复解的“多选项同时成立”数学漏洞**（反证了生产链路强制启用 Step 2 逐项独立核验 + 简答优先 + 单人一键纠错的绝对必要性），并已随即收紧 Step 2 逐项真值校验。
- **宣传 / 复盘亮点**：
  - **真正在“好不好学”上甩开原文直灌**：异源盲评实证——面对首次学习新章的新手，直接把整章原文塞给大模型容易写成长达 3,700 字的“助教逐节目录”，而升级后的主线蒸馏 + 螺旋深度能按 3–5 个核心问题重构主线，轻松读薄上手，双领域教学盲评均领先 **+2.0~+2.25 分**；
  - **告别“学没学都能靠三观选对”的送分废题**：在工科/Agent 架构题上，一眼送分率直降 **62.5 个百分点**，错误选项升级为“改 1 个实质设计边界就会成立”的近邻机制陷阱；
  - **从小学习题到考研真题都能自然适配**：修掉 `2000题` 误判年份，无年份练习册自动切中性「题型/练习题」视角，绝不生搬硬套“真题/年份”。

---

## 2026-12-28 P1 考法地图、行为教练与精确复测全栈落地 + 线上模型 v3 复测（Arm C 盲评 9.375 反超原文直灌 9.125，盲答校验 3/3 满分通过）

- **发现来源**：阶段路线图推进（P1-01~P1-04 交付与真实考研高数资料 v3 复测验证）。
- **问题现象（用户痛点）**：
  1. 备考用户上传多年真题与教材后，缺少“跨年高频考法、常改的决定性条件、历年原题一键回溯”的清晰视角，且担心把文字相似但关键条件相反的题错误合并、或重复导入扫描件虚增频次；
  2. 学习中模型容易把单次错题或派生记录夸大成“反复犯错”、乱贴“马虎/粗心”标签、或者给熟练学生反复弹出啰嗦提示；
  3. 复习排期容易把跨自然日（如 20 日 23:55 → 22 日 00:05 实际仅 24 小时 10 分）误标成“已满 48 小时独立复测”，前端如果另开重型统计页又会信息过载、看不懂。
- **真实根因**：此前仅完成 P0 单卷三层蒸馏，尚未在标准账本之上构建可重建的跨卷考法聚合、先排因根证据门槛、无感五级支架渐撤与精确 UTC 48h/七日异题×陌生情境联合判定层。
- **解决思路与落地方式**：
  1. **零新增数据库表，全量可从标准账本重建（PG16 零漂移）**：复用 `question_sources`、`question_analyses`、`learning_events`、`wrong_questions`、`outcome_retests`，无需任何新迁移。
  2. **P1-01 跨年考法地图与混排辨析（`exam_pattern_map_service.py` + `folder_distillation_service.py`）**：支持年份提取与诚实可比年份口径（`6/8 年` + 明列 2 年未纳入原因）、重印/改号去重、20 组条件极性轴防相反条件误合并、真题/教材/错题三列分计、`reserved` 与跨用户零泄露，以及隐藏方法名的混排辨析练题。
  3. **P1-02/03/04 行为归因、五级支架渐撤与精确 UTC 复测（`p1_behavior_coach_service.py` + `/api/question-distillation/p1/*`）**：排因优先 + 根证据防虚报（模型宣称 9 次仅 1 根仍展示 1 次）+ 14 天跨日跨任务门槛 + 否认/排除即时生效；五级支架状态机（前三级不授独立通过、连错 2 次自动退回、跨任务延迟独立 2 次暂停常规提醒、跨学科隔离、未曝光不计功过）且前台路由层彻底剥离内部等级词；精确 UTC 48h 锚定最晚事件（24h10m、47:59:59 均不误报满 48 小时）、七日异题与陌生情境严格同题联合判定、单题标错即时刷新反馈与报告。
  4. **克制型零杂乱前端接入（零新增一级页面）**：仅在现有页面轻量嵌入——文件夹导图工具栏（仅 ≥2 份真题时显示 `导图 | 考法` 切换、`ExamPatternMapPanel` 默认 Top 5 卡≤2行）、题卡无感按需提示 `QuestionScaffoldHint`、题后单按钮反证 CTA（`PracticeFeedback`）、可展开原答依据并剔除的 `P1BehaviorSuggestionCard`、精确复测徽章 `RetestIntervalBadge` 与无样本彻底隐身的 3 信号卡 `LearningGrowthSignals`，内置 24 词前台禁用术语自动测试红线。
  5. **全栈验收 + 云端 `gpt-6.1-sol` 真实高数 v3 复测**：
     - 后端 SQLite 80/80 全过；隔离 PostgreSQL 16.15 `alembic check` 零漂移 + P1 路由 asyncpg E2E 全过；前端 `tsc` / ESLint 零告警 / `css:audit` / `i18n-audit` / Vitest 82/82 / `npm run build` 全绿；
     - 真实《张宇30讲》+《张宇1000题》第 6 章 v3 复测：独立盲答复解 **3/3（100%）自动验证通过**（M1 LaTeX/Unicode 误杀彻底消除），随机盲评（`seed=20260420`）**Arm C v3 以 `9.375` 分正式反超全量原文直灌 Arm A（`9.125` 分）**，其中最小反事实精准度 `9.5 vs 9`、数学严密性与答案正确率 **`10 vs 9`（双维零错误标记）**。
- **宣传 / 复盘亮点**：
  - **三层蒸馏正式反超“整本原文直灌”**：经过三轮真实考研高数 PDF 盲评打磨，三层蒸馏从首轮 `5.75` → 次轮 `9.25` → 终轮 **`9.375` 分正式超越原文直灌（`9.125`）**，数学严谨度 10/10 满分、独立盲答校验 3/3 全过，同时多轮对话省下 **77%+ Token**；
  - **跨年考法地图“说真话、不乱并”**：真题/教材/错题分栏清楚，未扫描年份坦诚单列绝不虚报 100%，相似题干但改了一个关键条件（如“有放回 vs 不放回”）绝不乱合并；
  - **越来越懂你、也越来越安静**：没有密密麻麻的新后台页，也绝不拿“L1~L5”“马虎/粗心”之类黑话或标签轰炸学生；越熟练提示越少直至隐身，真正隔满 48 小时才亮起一枚清爽的「独立复测」。

---

## 2026-12-28 P0 三层题目蒸馏完整交付收口｜生产 PDF 乱码/扫描件视觉 OCR 兜底、PG16 实库迁移零漂移、盲答公式等价微调与克制型极简前端 UI

- **发现来源**：站长实测复盘与交付验收（针对真实高数 PDF 实测 v2 留下的 2 项小微调与生产落地 3 项缺口一次性闭环）。
- **问题现象（用户痛点）**：
  1. 真实扫描件教材（0 字文本层）或含 MathType PUA 乱码（`\ue000-\uf8ff`）的理工科习题 PDF 直接上传时，若生产解析链路未检测公式乱码，会把残缺乱码当成干净文本直接入库；
  2. 独立盲答复解在 Step 1 使用 LaTeX（`$0<x\leq 1$`）、Step 2 使用 Unicode（`0<x≤1`、`x−1`）时，虽然数学反例完全一致，却会被保守误标成 `needs_check`；部分最小反例题干未把原设定完整写进学生题面；
  3. P0 三层蒸馏尚未在 PostgreSQL 16 真实数据库验过迁移与回归，前端也缺少题源轻扫状态、一键纠错与最小反例提示入口。
- **真实根因**：
  1. `pdf_ocr_service.py` / `material_service.py` / `material_workspace_service.py` 原有扫描件判定仅看字符数，未对正文页抽样和 PUA/替换字符/`(cid:N)` 公式乱码做检测与自动转视觉 OCR；
  2. `question_variant_service.py` 的 `_answers_equivalent` 缺少 LaTeX 与 Unicode 数学符号的比对前归一化，Step 1 提示词也未硬性要求题干自包含原设定与改动条件；
  3. 前端尚未对接 `/api/question-distillation/*` 路由，需在保证零杂乱的前提下补齐极简触点。
- **解决思路与落地方式**：
  1. **v2 两项精细打磨（`question_variant_service.py` + `test_tier2_variant_and_practice.py`）**：新增仅用于比对的 `_normalize_math_for_comparison`（统一 LaTeX 与 Unicode 数学算符/上下标/希腊字母，且不改动展示字段），实测 M1 真实答案通过校验同时严防正反结论/数值/公式冲突；收紧 Step 1 提示词要求学生题干 100% 自包含（显式交代原设定与唯一改动条件，零剧透）；
  2. **生产 PDF 视觉 OCR 兜底（`pdf_ocr_service.py` + `material_service.py` + `material_workspace_service.py` + `test_pdf_pua_ocr_fallback.py`）**：新增 `detect_pua_or_formula_corruption`（过滤正常列表项目符号防误报）与正文多页抽样 `probe_pdf_text_quality`，支持按页仅把 0 字扫描页或 PUA 乱码页路由至视觉 OCR 并永久缓存，允许 OCR 覆盖旧乱码但严保干净原文与用户编辑；无视觉模型时优雅降级并返回清晰中文提示；
  3. **PostgreSQL 16.15 隔离实库全链路验收**：在独立临时 `postgres:16` 容器验证 `alembic upgrade head → downgrade -1 → upgrade head`、`alembic check` 零 Schema 漂移、`test_postgres_release_gate.py`（11 passed）、`test_chapter_prep.py`（8 passed）、`qa_v21_database.sh postgresql`（8 passed）及 9/9 题目蒸馏 asyncpg 端到端回归全绿；
  4. **克制型极简前端接入（`frontend/`）**：零新增一级页面，仅接入 3 处轻量触点——资料/章节单行状态胶囊 `QuestionDistillationPill`（0 题时彻底隐藏、有争议/待核查才亮 6px 小琥珀点）、题卡角落轻气泡纠错 `QuestionDisputePopover`、以及默认折叠且交卷前零剧透的最小反例条 `QuestionVariantStrip`；通过 `tsc`、ESLint 零告警、`css:audit`、`i18n-audit`、Vitest 71/71 与生产构建。
- **宣传 / 复盘亮点**：
  - **扫描件与 MathType 乱码 PDF 上传即识别**：自动识别纯扫描页和隐蔽公式乱码页，按需调用视觉模型还原标准 LaTeX，干净页直读零额外消耗，无视觉模型时也绝不把乱码偷偷塞给学生；
  - **零杂乱、零剧透的克制学习体验**：不加臃肿数据后台页，资料页只多一条轻盈胶囊，做题卡上最小反例默认收起且交卷前严守防剧透，发现题干或答案有错一键就能标错撤回；
  - **SQLite + PostgreSQL 16 双库零漂移交付**：全链路迁移可升可退、双库实测全绿，为后续 P1 跨年考法地图与五级无感支架渐撤打下稳固底座。

---

## 2026-12-28 真实考研高数 PDF 线上模型 A/B 实测｜三层蒸馏首轮暴露 4 项隐性缺陷并完成 v2 复赛闭环（盲评质量 5.75→9.25 追平全量直灌，每轮省 77.6% Token）

- **发现来源**：站长自查与真实资料端到端评测（直接上传真实教材《26张宇基础30讲（高数）》第 6 讲 22 页扫描版 + 《26张宇1000题》第 6 章 22 道含 118 处 MathType PUA 乱码的习题 PDF，调用云端 `gpt-6.1-sol` 在隔离环境完成「全量原文直灌 Arm A vs 三层蒸馏漏斗 Arm C」双盲对比测试）。
- **问题现象（用户痛点）**：
  1. 旧版硬截断基线（`MAX_CHAPTER_INPUT_CHARS=12000`、`exercises[:5]`）面对真实单章 34,320 字教材和 22 道习题时，会静默丢弃 **65.03% 章节正文** 与 **78.26% 课后题**；纯文本 PDF 提取还会把 19/23 道题中的 118 个公式符号读成乱码；
  2. 首轮实测（v1）中，虽然三层蒸馏每轮对话已省下 **78.58% Token**，但随机匿名盲评质量仅得 **5.75/10**（对比原文直灌 **9.5/10**），暴露出 4 个单靠单元测试发现不了的真实产品缺陷：
     - 选题阶段只靠 0 Token 关键词正则排序，错失关键题且无去重说明（选题分 5 vs 9）；
     - 错因反事实硬绑到“已选中的不相关母题”上（如拿微分不等式题强改去考导数零点计数），导致跑题（反事实分 4 vs 9.5）；
     - `question_variant_service` 对展示文本误用 `NFKC` 归一化，把数学上标 `b²-a²` 破坏成 `b2-a2`；
     - 扫描题库 OCR 里的重复页眉页脚（如 `第 43 页，共162页`、`张宇 1000 题 · ...`）渗入题干末尾，且盲评展示漏传选择题选项。
- **真实根因**：
  1. `targeted_practice_service.py` 过度追求 0 Token 规则打分，未利用紧凑 Tier 1 目录让大模型做低成本语义选题，也缺少“错因→最匹配原题或转教材知识卡”的路由判断；
  2. `question_variant_service.py` 将内部等价比对用的 `NFKC` 清洗误用到了面向学生的展示字段，且强依赖必传原题 `source`，无法在题库无直接对口母题时基于章节知识卡直接构造最小反例；
  3. `question_source_service.py` 未过滤多页 OCR 的重复运行页眉/页脚与水印行。
- **解决思路与落地方式**：
  1. **紧凑 Tier 1 语义选题与错因路由器（`targeted_practice_service.py`）**：新增 `semantic_select_from_tier1`（仅用 ~4.3k Token 的紧凑目录替代 ~25.5k 原文做高区分度语义选题并产出 `dedup_rationale`，比原文直灌省 **83.25%**）与 `match_anchor_for_misconception`（题库有对口原题则锚定该题，无对口母题自动切换 `knowledge_card` 模式，避免强行跑题）；同时保留 `originals_only=True` 严守 0 LLM 调用边界；
  2. **无损公式展示与知识卡直出反例（`question_variant_service.py`）**：展示字段改用不走 `NFKC` 的 `_preserve_text`（保住 `b²-a²` 与标准 LaTeX），支持 `source=None` 纯知识卡最小反例生成，并明确“优先直击学生误区，其次参考原题”；
  3. **多页 OCR 重复页眉页脚过滤（`question_source_service.py`）**：识别 `[P.N]` 翻页边界处的重复页眉、页码脚标与水印行，同时严格保护 `$$` 公式块与正常题干；实测 22 道真实《1000题》页眉页脚渗入降至 `0`；
  4. **v2 实测复赛验证（`experiments/eval_question_distillation_ab.py`）**：40 项单元测试全绿，云端 `gpt-6.1-sol` 盲评复赛中 Arm C 得分从 **5.75 飙升至 9.25/10**（对比 Arm A **9.375/10**，差距仅 0.125 分；其中**数学严密性与答案正确率 Arm C 10/10 反超 Arm A 9/10**，选题区分度 9 vs 9 打平）；同时全基准总消耗降低 **51.67%**（111,949 vs 231,637 Tokens），5 轮连续追问每轮边际省 **77.56% Token**（5,763 vs 25,688 Tokens/轮），仅需 **2.07 轮** 即可打平全部前置蒸馏成本（含章节知识蒸馏），5/10/20 轮摊销后分别净省 **45.51% / 61.54% / 69.55%**。
- **宣传 / 复盘亮点**：
  - **真题实战验证：省 77% 对话算力，教学与数学严谨度照样拉满 9.25/10**：拿《张宇30讲》+《张宇1000题》实测，三层蒸馏不是“压扁信息换省钱”，而是用 1/6 的上下文把全章脉络和题库结构喂给模型，数学严密性甚至拿到盲评满分 10/10，连续追问 20 轮直接省近 70% Token；
  - **用真实难点逼出真优化**：实测抓出了“上标变下标、页脚粘题干、硬凑母题跑题、规则挑题不够聪明”4 个隐性坑并一次性修完，从 5.75 分追到 9.25 分，确保上线给学生用的是真打磨过的能力；
  - **扫描件与公式乱码一样稳**：面对 0 字扫描教材与 118 处 MathType 乱码习题，视觉 OCR 零失败还原 LaTeX，配合新分区与去截断引擎，彻底告别旧版丢 65% 正文和丢 78% 习题的顽疾。

---

## 2026-12-27 三层渐进式题目蒸馏引擎全链路落地｜Tier 0 零截断切题、Tier 1 轻扫全卷、Tier 2 按需精析与实时最小反例（本地验收通过，未发布）

- **发现来源**：架构演进与用户备考真实反馈（长真题卷漏尾题、含图题一刀切报废、分开上传的“真题卷 + 解析卷”配对不上、章节测验只看前 5 题漏掉关键变式、且不能拿死板参数模板框住大模型能力）。
- **问题现象（用户痛点）**：
  1. 超过 30 题或 12,000 字的真题卷被硬截断成残缺 JSON，教材习题超 80 题或超 1,000 字直接被丢掉，章节测验只传前 5 题导致第 9 道改变关键条件的好题被埋没；
  2. 带“如图/下表”的理工科真题直接被判死刑，且同一文件夹里的 `2024真题.pdf` 与 `2024真题答案解析.pdf`、紧凑答案表（`1-5 ABCDA`）无法自动关联；
  3. 如果在后台把所有题提前重度蒸馏成大段 JSON 或死模板，既烧干 Token、打爆本地 Ollama 超时，又束缚大模型在学习中根据学生原话灵活追问和构造反例的能力。
- **真实根因**：`exam_distillation_service.py`（`items[:30]`、`[:12000]`、`_sanitize_exam_raw[:40]`）、`textbook_exercises.py`（`[:80]`、`<=1000`、`len(parts)<16`）与 `chapter_quiz_service.py`（`exercises[:5]`）均存在静态硬裁切，且缺少独立的逐题源版本表与分层按需分析机制。
- **解决思路与落地方式**：
  1. **精简双表底座（Alembic `20261227_114`）**：仅新增 `question_sources` 与 `question_analyses` 两张用户隔离表，完成 `account_data_graph` 隐私红线注册与删资料级联清理；
  2. **Tier 0 零成本高保真解析（`question_source_service.py` + `textbook_exercises.py`）**：彻底移除所有题量/长度/选项/答案截断，支持大题公共材料与子问路径、同卷分节重号独立 `locator`、正文例题、紧凑答案表（`1-5 ABCDA`）、同文件夹真题+答案卷自动配对、含图题 `page_image_refs` 绑定、结构化 JSON 题库接入，并在教材知识蒸馏中按正文/习题分区杜绝双蒸；
  3. **Tier 1 轻扫全卷 + Tier 2 按需精析（`question_distillation_service.py` + `exam_distillation_service.py`）**：按真实 `ModelProfile` 窗口与云端/本地 Ollama 档位动态分批（大窗云端 48 题整卷 1 批轻扫、本地小模型自动缩批防超时），缺项定向单次补扫，公式容错引文对齐（`$P(A|B)$` 匹配 `P ( A | B )` 同时拦截伪造条件），按需缓存深度剖析，并内置单人一键标错与受污染错题撤回；
  4. **全学科实时最小反例 + 0 秒冷启动出题（`question_variant_service.py` + `targeted_practice_service.py` + `chapter_quiz_service.py` + `routers/question_distillation.py` + Coach `plan_targeted_practice` 工具）**：不搞死板参数模板，直接带着完整原题+知识卡+学生错答实时构造只改一个决定性条件的最小反例，经盲答独立复解双路校验且严守 `practice` 红线；上传资料 0 秒冷启动开考，智能挑出改变条件的代表题（如 9 题中选中第 9 题），正式模式与“先讲不考”严格禁用。
- **宣传 / 复盘亮点**：
  - **长卷 120 题、卷尾最后一问一个不漏**：彻底消灭 30 题/前 5 题/12,000 字硬截断，还支持真题卷与答案解析卷同文件夹自动配对、紧凑答案表秒解与含图题多模态识别；
  - **省 70%+ 后台算力，还把模型最强脑力留给你做错的那一刻**：后台只做 0 Token 精准切题和轻量考法全卷扫描，真正卡壳时再让大模型结合你的具体错话，现场量身定制“只改一个条件”的最小反例并做独立复解核验；
  - **发现题有问题一键标错，绝不污染你的学习档案**：单人标错立刻冻结该题并撤回对错题本/画像的误伤，支持补充更正或等价新解。

## 2026-12-27 第零阶段落地与蒸馏策略架构优化｜去 12k 截断、记忆/DNA/夜读可靠性收口与三层渐进式蒸馏定稿（本地已验收，未发布）

- **发现来源**：项目负责人请求全面评审题目蒸馏方案，排查过度设计、多余限制对模型真实能力的束缚以及存量基础体验隐患。
- **问题现象（用户痛点）**：
  1. 现有教材章节与单篇知识蒸馏仍卡在 12,000 字符硬截断，长章节尾部和长文章中段（`[...中段略...]`）直接被砍掉，白白浪费用户配置的大窗口模型；
  2. 同一条错题或聊天内容经摘要、夜读、错题本重复回流时，可能被当成多次独立观察自动升级为长期记忆；模型抽反用户偏好（“希望用导图”提成“不要用导图”）还会溜进观察池；编辑重发同一条消息 8 次也会提前触发学习 DNA 门槛；
  3. 笔记夜间诊断若模型编造笔记原句可能被静默放行，同秒替换教材正文时旧探针未及时失效，点开反例中断后无独立恢复口，且夜读每轮裸取 50 人缺少资格过滤与游标轮转，用户多了会饿死后排账号；
  4. 原题目蒸馏方案试图在后台提前把所有题目重度蒸馏成 15 字段契约与强参数数学模板，既容易在长卷大输出下退化/超时、烧干 Token 与本地算力，又过度偏向数学题且与个人私有资料 `N=1` 场景下的群体统计相冲突。
- **真实根因**：
  1. `material_distillation_service.py` 沿用固定常量 `MAX_CHAPTER_INPUT_CHARS = 12000`，未接入 `ModelProfile / compute_budget`；`silent_ai_policy.py` 对非字符串属性直接调用 `.strip()` 触发 `TypeError`；
  2. `memory_decision_policy.py` 缺少稳定 `root_id` 去重与事实锁，`_apply_memory_candidate` 未在入口直接拦截极性翻转，`_count_substantive_user_turns` 未按 `is_active_variant` 与 `variant_group_id` 去重；
  3. `note_diagnosis_service.py` 缺少读取时的实时原文引文复核、独立 `surfaced` 恢复接口及按未处理版本+游标的轮转调度。
- **解决思路与落地方式**：
  1. **Step 0 代码全量落地（零迁移）**：改造 `material_distillation_service.py` 按真实模型窗口整文直读（仅真超窗时无损分段合并）；加固 `silent_ai_policy.py` 类型安全；为 `memory_decision_policy.py` / `conversation_digest_service.py` / `learner_dna_distillation_service.py` 补齐极性拦截、稳定 `root_id` 去重、并发锁、活跃变体组计轮与人格标签/虚报次数清理；为 `note_diagnosis_service.py` / `routers/notes.py` 补齐双引文与同秒换文实时复核、`GET /diagnosis-probes/{id}` 与 `include_surfaced` 恢复路径及 50 人/轮资格游标轮转（覆盖 120 人无饿死）。新增 `test_step0_distillation_and_reliability.py`，10 个核心测试集共 **62 passed, 0 failed**。
  2. **蒸馏设计全面瘦身定稿**：更新[设计与验收单](2026-12-27-question-distillation-and-learning-coach.md)、[路线图](../../roadmap.md)、[需求基线](../../requirements.md)与[项目进度](../../progress.md)，确立 **「Tier 0 零成本高保真切题（含图页引用+跨文件答案配对）→ Tier 1 轻量全局考法扫描 → Tier 2 学习中按需实时精析与全学科最小反例（JIT）」** 三层策略，砍掉 P0 重型参数模板/手写验证器注册表及私有场景超前群体统计/IRT。
- **宣传 / 复盘亮点**：
  - **长文章/长章节一字不漏**：彻底告别 12,000 字“截尾吞中段”，你配了多大上下文窗口就吃满多少，小窗口本地模型也自动无损分段合并；
  - **更懂你、绝不乱记账**：同一件事反复提绝不重复加权，编辑重发不虚涨画像门槛，反话抽偏直接拦死，拒绝给学习者乱贴“马虎/粗心”标签；
  - **更聪明也更省算力的三层渐进式蒸馏**：先用极低成本把全卷考法脉络扫清楚，真正练到、卡住时再让大模型结合你的原话实时定制反例与追问——不设死框框，让模型真正发挥实力。

## 2026-12-27 设计复查｜长卷完整性与命题模型的适用范围（待开发，未发布）

- **发现来源**　项目负责人提出固定输入限制可能浪费模型能力，要求复查命题模板与验证规则。
- **问题现象**　卷尾题、长题最后的条件可能还没发给模型就丢了。固定模板还可能遗漏学生提出的有效新解。
- **真实根因**　试卷解析、请求组装和响应清洗分别存在长度或条数截取。本轮用合成题复现 36 题只发前 30 题、12,000 字符截断 JSON 及单题尾部缺失。模板误拒属于待评估风险。
- **解决思路与落地方式**　更新[既有 P0、P1、P2 与验收](2026-12-27-question-distillation-and-learning-coach.md)。按模型容量完整处理题组，允许模板外出题与新解，用错因追问、留出年份和题目质量反馈分别核对诊断、泛化及误判。 蒸馏方式对照、留出年份覆盖率与测试报告仅供研发选型，不作为用户功能或宣传演示。
- **宣传 / 复盘亮点**　可用“最后一题能不能练、换个解法会不会误判、题出错了怎么纠正”做验收演示。实际修复与学习效果尚待验证。

## 2026-12-27 用户反馈与设计记录｜从原题到独立判断（待开发，未发布）

- **发现来源**　多位试用者通过项目负责人反馈希望支持真题蒸馏。负责人进一步提出覆盖教材课后习题、正文例题和其他练习入口。结合当前工作区复核。
- **问题现象**　用户需要练到题目真正考查的判断。重复换数字很难看出是否理解了关键条件，答对原题也无法说明换情境后能独立完成。
- **真实根因**　章节测验单独提供的习题列表截取前五道，试卷模型输入取前 30 道并有字符截断。完整切题与逐题分析存在覆盖差异，各入口尚未共用一套可核查的考查目标与作答依据。长期习惯是否改善仍待验证。
- **解决思路与落地方式**　已记录[分阶段设计与验收](2026-12-27-question-distillation-and-learning-coach.md)。先接通来源、题眼、变式与独立判定，再按行为证据逐步撤除帮助。排期见[路线图](../../roadmap.md)。
- **宣传 / 复盘亮点**　后续演示可用“只改第一次是否看到球的颜色，为什么答案变了”展示训练价值。本条仅记录需求与设计，暂不承诺已上线、提分或习惯改变。

---

## v2.5.3 迭代（2026-12-26 ~ 2026-12-27）— 桌面端融合顶栏与静默更新、主教练实时流与全域工具、原版保真预览、AI 知识星图降噪与蒸馏全套体验升级

- **状态**：已提交合并至 GitHub `main` 并打 `v2.5.3` 标签正式发布（网页端、服务端与桌面端同步发版）
- **发布说明**：[v2.5.3 正式发布说明](../../../release-notes-v2.5.3.md)
- **详细技术文档**：
  - [桌面端无框融合标题栏、静默自动下载更新、侧栏自动收起、Anki 遮罩与资料/笔记互通方案](./2026-12-26-desktop-ux-anki-notes-drag-polish.md)
  - [独立「学习 DNA」旗舰档案页与记忆精简净化设计记录](./2026-12-26-learner-dna-standalone-page-and-compaction-polish.md)
  - [资料库默认自动归纳整理（Smart Auto-Filing）设计方案](./2026-12-26-smart-auto-filing-materials-design.md)
  - [消息未改字重发修复与 Antigravity 式实时思考/执行流改造](./2026-12-27-edit-resend-and-antigravity-live-streaming.md)
  - [网址导入图片本地化转 MD、重试多版本切换与主教练全能工具集扩展方案](./2026-12-27-url-offline-images-retry-variants-and-coach-tools.md)
  - [主教练全域感知与受控编辑、客观事实只读红线及记忆/DNA 三色静默自治方案](./2026-12-27-coach-full-awareness-and-silent-memory-autonomy.md)
  - [文档原版保真（Word/PDF/MD）、LaTeX 公式修复、知识星图降噪批量清理与界面去黑话方案](./2026-12-27-doc-fidelity-latex-graph-hygiene-and-plain-ui.md)
  - [知识星图严格约束与 AI 自动筛查（双层净化）方案](./2026-12-27-concept-graph-strict-hygiene-and-ai-triage.md)
  - [知识蒸馏「值不值得蒸」自动门槛守门方案](./2026-12-27-distillation-worthiness-gate.md)
  - [Word/PDF 预览居中满宽与全屏阅读、蒸馏一键取消及自适应并发蒸馏方案](./2026-12-27-preview-fit-cancel-and-concurrent-distillation.md)
  - [蒸馏条默认收纳与停用已蒸馏结果、导图品牌化加载体验及设置内并发可调方案](./2026-12-27-distillation-ux-polish-disable-and-settings.md)

### 站长深度走查发现的问题与优化落地

| # | 发现来源 | 问题现象（用户痛点） | 真实根因 | 解决思路与落地方式 | 宣传 / 复盘亮点（可直接摘用） |
|---|---|---|---|---|---|
| 1 | 站长自查 | 更新提示卡片里直接显示原始 HTML 标签 `<h1>启问 Maieutor v2.5.2</h1>` | `electron-updater` 拉取的 GitHub Release Notes 默认是 HTML 片段，前端直接截取第一行渲染 | 在 `updateDisplay.ts` 新增统一 `formatReleaseSummary` 清洗工具：先将块级 HTML 标签转换行、剥离标签与解码实体，再跳过重复版本号/时间前缀，提取真正首条亮点 | **清爽可读的更新说明**：彻底告别原始 HTML 代码露馅，一眼看清本次核心升级 |
| 2 | 站长自查 | 桌面端打开后不会自动监测并预下载新版本，必须先手动点检查/下载再等很久 | `desktop/src/autoUpdate.js` 将 `autoDownload` 设为 `false`，且 `main.js` 受 6 小时冷却拦截了每次启动检查 | 启动即刻检查更新并开启后台静默下载（`autoDownload = true`），下载完毕后不打断当前学习；用户随时点击左下角/设置/浮卡的「更新并安装」即刻拉起安装；若仍在下载中，展示实时进度条与速度，下完自动跳转安装界面 | **无感预下载，点一下立刻升级**：打开软件自动后台把新版下好，想装时点左下角「更新并安装」秒进安装器，带实时进度条 |
| 3 | 站长自查 | Windows 桌面端顶部仍有一条黑色原生标题栏外框，观感不像微信等现代原生桌面应用 | Electron `BrowserWindow` 仅隐藏了菜单栏，未启用 Windows 融合标题栏 | Windows 下启用 `titleBarStyle: 'hidden'` + `titleBarOverlay`（高度 52px 精准对齐应用顶栏，随浅/深色主题实时同步配色），将顶栏和品牌区设为可拖动区域并为右上角 `— □ ×` 与右侧快捷工具栏预留安全避让 | **微信级无框融合顶栏**：彻底干掉 Windows 顶部黑框，桌面客户端与页面融为一体，浅暗主题自适应 |
| 4 | 站长自查 | 打开右侧「今日任务」面板后，点击页面其他地方不会自动收起，必须再点图标或关闭键 | `RightUtilityRail.tsx` 仅绑定了 `Esc` 键关闭，缺少点击外部自动收起监听 | 在捕获阶段监听外部 `pointerdown` 自动收起面板（排除面板内部、工具轨、输入法合成及下拉浮层），且外部点击收起时绝不抢夺用户刚点中的输入框焦点 | **丝滑不挡视线**：看完今日任务直接点正文继续写或学，任务面板自动隐去不抢焦点 |
| 5 | 站长自查 | Anki 记忆卡列表页直接把所有答案明文展示出来，一扫眼就产生「我好像懂了」的错觉 | `CardsPage.tsx` 列表行直接明文渲染 `card.back` 且带 `title={c.back}` 悬停提示 | 默认用磨砂胶囊「点击显示答案」遮罩所有背面内容（同时去掉悬停 `title` 防偷看）；支持单张卡片点击展开/收起，顶部提供一键「显示答案 / 隐藏答案」开关 | **真正防偷看的 Anki 记忆卡**：默认遮住答案杜绝「伪掌握」错觉，先回忆再点开自检 |
| 6 | 站长自查 | 资料库空状态文案过长，同时放了「上传资料或 ZIP」「选择文件夹」「网址导入」三个重复按钮，底部还贴了一大段格式说明压在「我的笔记」下面 | 历史迭代不断往空状态和底部堆砌按钮与格式清单，未按层级合并 | 精简资料库空状态为 1 句话 + 2 个按钮（「新建 Markdown 文档」+ 合并后的「上传资料或文件夹」菜单），删去中心重复的「网址导入」与底部冗长说明；「我的笔记」空状态精简为一句提示 | **极简清爽的资料与笔记栏**：去掉重复按钮和大段文字说明，打开资料库一眼直达核心操作 |
| 7 | 站长自查 | 「我的笔记」只能拖拽不能像资料库一样上传文件/文件夹；资料与笔记之间也无法互相拖拽转换 | 笔记区缺少文件/文件夹导入接口与触发入口，两棵目录树彼此孤立未打通跨区拖拽 | 后端新增 `POST /api/notes/import-file`（复用安全文本提取与 ZIP 嵌套目录导入）；前端给「我的笔记」补齐与资料库一致的「上传笔记（文件/ZIP、文件夹）」入口与外部拖入；全面打通**笔记 ↔ 资料双向拖拽**（纯文本/Markdown 安全迁移，PDF/图片等二进制资料提取内容生成关联笔记并保留原件防丢数据） | **资料与笔记彻底打通**：笔记同样支持整夹与 ZIP 一键导入；想把笔记升格成教材资料、或把资料转成个人笔记，鼠标一拖即可完成 |
| 8 | 站长自查 | Windows 桌面快捷方式仍显示默认 Electron 原子图标 | (1) `desktop/assets/icon.ico` 全层被 Pillow 存为 PNG 且 `planes=0`，不符合 Windows Shell/NSIS 16–128px 32 位 DIB/BMP（`planes=1`）规范；(2) `createDesktopShortcut: true` 覆盖升级时不重建旧 `.lnk` 导致系统图标缓存沿用旧图标 | 重生成严格符合 Windows 规范的多分辨率 `icon.ico`（16–128px 32 位 DIB + 256px PNG，`planes=1`），`package.json` 启用 `createDesktopShortcut: "always"` 并在 CI 冒烟校验 `Maieutor.exe` 内嵌 7 层图标资源 | **彻底告别 Electron 默认图标**：桌面快捷方式、任务栏、安装包全链路统一展示 Maieutor 品牌图标 |
| 9 | 站长自查 | AI 设置页缺少「一键清空」入口，「高级设置」里又挂着冗长的「连接管理」（清除 Key / 删除连接 / 停用），且「教练记忆与工具」底部两行只读的默认上限描述多余 | 表单填错或重配缺少一键清空；「停用某个供应商」埋在二级连接管理卡片里与删除/清 Key 混杂；模型上限已按模型配置，底部只读说明冗余 | 移除整个冗余的「连接管理」卡片；在已保存供应商配置卡顶部直接提供一行简洁的 **「启用此供应商」** 开关（支持多供应商混搭与一键停用，配合「按场景指定模型」实现如 Claude 主对话 + GPT 记忆整理）；操作栏新增 **「一键清空」** 按钮；删除「教练记忆与工具」底部两行冗余默认上限说明 | **多供应商自由混搭、配置页一眼清爽**：Claude 主讲 + GPT 整理记忆灵活组合，不用的供应商一键停用，填错一键清空，彻底砍掉多余管理面板与废话说明 |
| 10 | 站长自查 | 「我的学习 DNA」被挤在「长期记忆」顶部当一张普通折叠卡片，既占记忆列表首屏、视觉层次也偏平庸，未能体现核心认知档案的旗舰地位 | 长期记忆页本身是原始线索明细库，把 DNA 压在列表上方永远只能做普通通知卡，缺少专属画布与材质反差 | 将 **「学习 DNA」独立升格为「洞察」下的一级页面（`/dna`）**，与「学习报告 · 知识星图 · 长期记忆」并列；按暖纸本 + 深炭墨标本板画报风全面重构：首屏左侧大号 `Noto Serif SC` 卷首认知宣言、右侧深炭墨 **Obsidian 认知指纹标本板**（内置确定性生成的双链 DNA SVG 图腾、标本刻度与「查看教练看到的真实指令」结构化透视抽屉（默认自动拆解优先级声明、分块卡片、避坑清单、卡点领域标签与教练内置护栏，并支持一键切换「原始文本」与复制））；中段对称 Bento 协作区（沟通基调 + 长期记忆溯源联动 vs 教练避坑红线）；下段可交互盲区诊断卡（带可视化频次点阵与一键「针对此盲区向教练练一轮」）和梅子紫双轨「思维模型潜移默化升级」演化卡；「长期记忆」顶部精简为一条极简跳转轻入口（`→ 查看完整档案`） | **旗舰级专属「学习 DNA」档案页**：在「洞察」下与学习报告、知识星图并列呈现；暖纸本卷首宣言配深炭墨专属认知指纹图腾，盲区支持一键发起针对演练，还能随时拉开抽屉偷看教练拿到的真实指令 |
| 11 | 站长自查 | 「需决策 → 记忆精简」里暴露了大段带英文键名的原始 JSON（`{"action_id": "weakness_drill", ...}`），且大量明明高度相似或互补的记忆没自动合并、反而塞满待确认队列 | (1) `memory_compaction_service.py` 的 `_eligible()` 漏掉了 `agent_feedback`、`coach_feedback`、活跃度统计和原始 JSON 遥测行，且不同时间戳触发了数字冲突误判导致用分号生硬拼接整段 JSON；(2) `list_compaction_proposals` 未过滤已合并/忽略的失效僵尸提案，应用提案后也未清理重叠提案；(3) 规则相似度 `>=0.90` 与高把握互补合并（`risk=medium`）被过度保守拦下 | **三层根治**：(1) 后端扫描与列表层彻底隔离 `agent_feedback`/`coach_feedback`/运营统计及 JSON 遥测记录，自动隐藏并清理历史失效与重叠僵尸提案；(2) 前端 `MemoryCompactionPanel` 补齐防御性过滤与 `readableCompactionValue` 中文转译，彻底杜绝英文 JSON 字段外露；(3) 升级智能自动合并策略——相似/互补且无矛盾的记忆交给教练后台自动合并（支持一键无损还原），仅明显矛盾、硬数字冲突或真正模棱两可的条目才请用户拍板 | **记忆精简告别「代码露馅」与无效打扰**：彻底清除后台遥测 JSON 与失效僵尸卡片；相似互补的记忆由教练悄悄替你合并好，只有真正矛盾或拿不准时才来问你 |
| 12 | 站长自查 | 长期记忆列表菜单同时挂着「先不用这条」和「删除」两个近似项让人困惑；鼠标悬停在 `...` 按钮上弹出多余的黑色「操作」提示；元数据行还露出了 `conversation_digest`、`auto_policy` 等英文来源名 | 软忽略与删除并列在常用菜单里增加理解成本；`IconButton` 默认启用悬停 Tooltip；`SOURCE` 映射表漏掉了部分后台自动提炼的 `source_type` 枚举 | 精简「已记住」菜单去掉冗余的「先不用这条」，统一保留干净的「删除」（已归档页仍保留历史记录恢复）；给 `...` 菜单触发器加上 `noTooltip` 消除多余黑色悬浮框；补全 `conversation_digest` / `auto_policy` / `agent_memory_learning` 等全部来源标签的中文译名 | **长期记忆条目更清爽直观**：去掉近似重复按钮和多余悬停黑框，所有来源标注彻底告别英文技术名 |
| 13 | 站长需求 | 批量导入杂乱资料（教材、试卷、笔记混在一起）时，必须先手动建目录分类再导入，整理成本高 | 资料库此前仅支持按拖入路径存放，缺少基于内容角色与已有目录的默认自动归类、防误拆保护与无损撤回闭环 | 新增默认开启的 **「资料库智能自动归纳整理」**：零新增工具栏按钮，拖入根目录散件或未排序混装杂夹后，后端先经 `doc_role_service` 识别教材/试卷/笔记/参考，再单批次轻量 AI 归类（优先复用已有目录，离线时保守匹配已有目录名，低置信度留在根目录，成套章节夹与手动摆放文件 `folder_source="manual"` 永久不动）；前端通过底部极简液态玻璃浮条明确提示去向，自动展开并高亮脉冲目标夹，支持一键定位、换位置与整批/单条原子撤回，设置页提供总开关 | **只管把乱糟糟的资料一股脑拖进来，剩下的交给我们**：教材、试卷、笔记自动归入合适文件夹并闪灯告诉你去哪了；不满意一秒换位或撤回，手动挪过绝不再乱动 |
| 14 | 站长需求 | 「我的笔记」重复上传/拖入同一份文件、导入含重复内容的 ZIP 或反复把同一份资料拖进笔记时，会建出多份重复副本 | 笔记文件导入接口 `/api/notes/import-file` 与前端本地笔记导入、资料转笔记链路缺少正文指纹去重 | 在后端 `/api/notes/import-file` 与前端 `handleNoteFiles` / `handleConvertMaterialToNote` 统一补齐归一化正文指纹去重（兼容换行符/首尾空白差异与 ZIP 批内查重）：重复导入自动跳过并直接定位沿用已有笔记，批量导入清晰提示自动跳过篇数，绝不影响手动新建空白笔记 | **「我的笔记」也支持自动去重**：同一份笔记、ZIP 里的重复文件或同一资料反复拖入不会再多出副本，自动定位到已有笔记 |
| 15 | 站长自查 | 聊天顶栏的 `↔` 宽度调节按钮及弹窗多余且打断沉浸感，用户更希望直接在聊天文本外侧边界悬停拖拽缩放 | 此前宽度调节入口做成顶栏 `Popover` 按钮 + 仅限输入框边缘的窄把手，未沿整列对话边界做成所见即所得的悬停拖拽轨道 | 移除顶栏 `↔` 聊天区宽度调节按钮与弹窗；在对话正文外侧左右边界新增**全高隐形悬停拖拽轨道**——平时完全隐形零干扰，鼠标移至正文外侧即柔和浮现全高虚线边界与随指针平滑跟随的三点胶囊把手（`col-resize`），按住左右拖拽实时对称缩放并显示像素值，双击边缘一键恢复默认宽度 | **无按钮沉浸式边界拖拽调宽**：顶栏更干净，鼠标划到聊天正文两侧边缘即现虚线与三点胶囊把手，一拖就宽、双击复原 |
| 16 | 站长反馈 | 让教练生成「整本书详细思维导图」时，执行记录连续 3 次报 `生成交互思维导图 失败`（`branches[0].label` 缺失 / `branches[0].title` 非法字段）并触发熔断提示，虽然最终正文仍渲染出思维导图，但红字报错很困惑 | (1) `PresentMindmapArguments` 顶层用 `title`、各层节点用 `label` 且开启 `extra="forbid"`，模型画整书多级结构时把 `branches[0]` 写成了 `title`（前两次漏写 `label`，第三次补上 `label` 却忘了删 `title`）；(2) `presentation_argument_refinement` 只回传第一条报错且未提示节点允许字段，导致模型连续盲改触发 3 次熔断，最终退回正文直接输出 Mermaid 导图源码（前端仍会渲染成导图，从而出现「报错但图又出来了」） | (1) 在 `MindmapLeafArg` / `MindmapRelationArg` / `PresentMindmapArguments` 增加无害别名自动兼容（节点 `title`/`name`/`text`/`topic` → `label`、`subtopics`/`items`/`nodes` → `children`、字符串叶子简写、关系 `from`/`to` → `from_label`/`to_label`、第 4 层叶节点冗余空 `children` 与超深第 5 层自动折叠进 `detail`），同时继续严格拦截真正的未知注入字段；(2) 将整书分支/子节点/关系上限温和放宽至 16/18/20 并对齐 `chat_mindmaps.py`；(3) 升级 `presentation_argument_refinement`，报错时同时给出精确非法字段路径与允许字段清单，一轮即可纠偏 | **整本书超长思维导图一次稳出，不再红字报错**：自动容错模型常见字段写法差异与深层大纲折叠，复杂全书脑图零重试直出交互画布 |
| 17 | 站长反馈 | 点击已发送消息的「编辑并从这里重新提问」当作重试使用，没有改动文案直接点「从这里重新提问」时毫无反应 | `frontend/src/features/coach/Turns.tsx` 的 `UserTurn.submit` 写死了 `if (next && next !== message.content) onEdit?.(next)`，把未改字的重发静默拦截了 | 移除 `next !== message.content` 拦截（仅在内容为空时禁用提交），使「不改字直接点从这里重新提问」无缝触发原地重生成或从该轮开分支重试 | **编辑即重试，零阻力**：想重跑某一条历史提问，点开编辑不改字直接发送即可重新生成 |
| 18 | 站长反馈 | 多步工具执行完后，执行记录被提前收起、页面长期停在孤零零的「正在整理回复…」，既看不到模型思考和长工具生成进度、像「卡死后一次性弹出」，又希望像 Antigravity 一样工作时实时展开思考与步骤、最终回答出来后全部自动收起 | (1) `request_params.py` 漏识别 `gpt-6+`（如 `gpt-6.2-sol`）为推理模型；(2) `ResponsesCodec` 未请求 `reasoning.summary="auto"` 也未解析 `response.reasoning_summary_text.delta` / `response.reasoning_text.delta`，`ChatCompletionsCodec` 漏了 `delta.reasoning`，`GeminiCodec` 漏了 `part.thought` 的 `ThinkingDelta`；(3) `turn_runtime.py` 忽略 `ToolCallStart`/`ToolCallArgsDelta` 导致长导图参数生成数十秒零反馈，且上游长推理缺心跳导致 300s 撞代理超时；(4) 前端 `TurnProcess` 在工具完成 480ms 后即提前折叠、`ThinkingStep` 默认折叠 | **全链路实时流式 + Antigravity 级工作区**：(1) 补齐 `gpt-6+`/Responses/ChatCompletions/Gemini 全协议实时思考流（对不支持 `reasoning.summary` 的中转站自动降级缓存防报错）；(2) `turn_runtime` 补齐长工具参数实时进度（`正在生成「生成交互思维导图」（已生成 X KB）…`）与上游模型流心跳保活；(3) 前端新增统一 `AgentWorkTray`：过滤工具轮间空白占位文本防止面板被拆散；默认保持单行清爽折叠（仅在用户手动点击时展开全部思考正文与工具明细），工作期间直接在单行标题栏实时滚动展示耗时、当前思考摘要、正在执行的工具或长参数生成进度；单步查无此号给出明确中文说明且不再把已圆满完成的回答误标为「执行失败」 | **清爽零打扰的 Antigravity 单行状态栏**：默认不展开刷屏，工作中在单行实时看到进度与思考动向，想看全过程随时一点展开，不再被误判的「执行失败」吓到 |
| 19 | 站长需求 | 网址导入仅保留了正文，网页里的插图会丢失或依赖外链（原帖一旦删帖或防盗链图片就会裂掉） | `safe_web_fetch.py` 的 `_MarkdownClipper` 未解析 `<img>` 标签，且 `POST /api/materials/import-url` 未将外链图片离线抓取保存到本地附件目录 | 升级 `_MarkdownClipper` 提取 `data-src`/`data-original`/`src`/`srcset` 并补全相对路径；新建公共服务 `web_material_importer.py`：SSRF 安全校验 + DNS 固定客户端并发抓取图片、魔数与 SVG XSS 校验后全部存进资料本地 `web_images/` 目录，并改写为 `/api/materials/{id}/assets/web_images/...`；抓取失败的图片优雅降级为纯文本占位提示，确保最终 Markdown **0 公网图片外链**，且主教练看图工具可直接读取这些网页配图 | **网址导入图文全离线永久保存**：贴个文章链接自动转成带本地配图的 Markdown，原帖删了也不裂图，AI 教练也能直接看懂文章插图 |
| 20 | 站长需求 | 点击「重新生成/重试」后旧版本回答直接消失，无法像 ChatGPT / Gemini 那样左右翻看对比上一版和这一版的差异 | `chat_replacement.py` 替换回答时会物理删除旧的 `ChatMessage` 及其思维导图/工具记录，缺少消息版本组留档与切换接口 | 新增 Alembic `20261227_113` 迁移（`chat_messages` 增加 `variant_group_id` / `variant_index` / `is_active_variant`）；同题重试保留旧版本正文、思维导图、题卡与工具记录不删除；新增 `POST /api/conversations/{id}/messages/{mid}/select-variant` 切换当前激活版本并隔离非激活版本不混入模型上下文；前端在「重新生成」按钮旁新增 macOS 玻璃态微胶囊 `‹ 2 / 2 ›` 一键前后切换对比 | **ChatGPT / Gemini 同款 `‹ 1 / 2 ›` 重试版本切换**：重试不怕覆盖掉上一版好回答，左右一键翻看对比文字与思维导图，选定哪版就顺着哪版继续聊 |
| 21 | 站长需求 | 没资料时想让主教练上网找资料直接收入资料库；想直接说「开始学习 45 分钟 XX」就自动开启番茄钟；希望主教练能从零设计学习路线、把核心概念写入知识星图、帮今日任务打卡，而不必全靠用户手动点页面 | 此前主教练写入类草案工具只有笔记/任务/复习卡/错题本，缺少资料库入库、即时番茄钟联动、知识星图写入、任务打卡完成与从零新建学习路线能力 | 扩展主教练 5 大新工具并接入按需触发词：(1) `import_material`（确认卡支持网址离线图文剪藏或教练讲义一键入资料库并触发蒸馏）；(2) `start_pomodoro`（直接创建番茄钟并通过 SSE `pomodoro_started` 实时驱动前端 `usePomodoroStore` 立刻开始倒计时）；(3) `add_concept_links`（确认卡批量写入知识星图节点与有向关系边）；(4) `complete_task`（确认卡打卡完成今日/目标任务）；(5) `create_learning_roadmap`（从零设计多阶段学习路线并直达 `/roadmap` 画布）；前端 `ActionDraftCards` 补齐 4 类全新确认卡与缓存联动 | **真正能动手干活的全能 AI 学习教练**：一句话让教练搜资料离线图文入库、说句「专注 45 分钟」番茄钟立刻开始倒计时、还能直接从零画学习路线、把知识点写进知识星图、学完自动帮你任务打卡 |
| 22 | 站长需求 | 希望主教练具备全系统最全视角（读遍资料目录、笔记全文、全部长期记忆与学习 DNA、番茄钟与测验明细、闪卡全量）并可受控编辑可塑内容，但严格守住「客观学习事实不可篡改」红线（例如绝不允许把 40 分钟番茄钟改成 60 分钟），且所有能力必须按需披露不撑爆上下文 | 此前主教练存在 5 大只读盲区（无记忆库全景体检、无 DNA 证据诊断、无番茄钟/测验/交接逐条流水、无资料目录树与单篇笔记全文阅读、无全量/易忘闪卡洞察）及 6 类可塑编辑缺口（记忆编辑/锁定/合并、DNA 修订/重算、改已有笔记、资料归类整理、精修闪卡/错题复盘、改未完成任务） | 确立并落地主教练「三层权限宪法」：(1) 新增 6 个延迟加载只读工具（`inspect_memory_system`/`inspect_learner_dna`/`inspect_study_records`/`browse_workspace_catalog`/`read_note`/`browse_review_cards`）+ 1 个按需加载 `self_audit` 全面体检 Skill，平时 0 上下文占用、命中口语首轮直出；(2) 新增 7 类受控编辑确认卡工具（`manage_memories`/`update_learner_dna`/`update_note`/`organize_materials`/`update_review_card`/`update_wrong_question`/`update_task`）及配套前端确认卡片；(3) 代码层与系统提示词双重锁死历史番茄钟、测验得分、FSRS 复习日志、每日统计与历史对话永久只读 | **全域洞察、受控能干、绝不造假的全能学习教练**：不占日常上下文，想体检记忆、深挖学习 DNA、复盘专注规律、润色旧笔记或理顺资料目录一句话搞定；真实专注时长与测验成绩铁律只读，绝不篡改事实 |
| 23 | 站长需求 | 长期记忆和学习 DNA 的后台更新仍会不时产生「需决策」打扰用户，且旧版用 `daily_decision_cap`（每天最多 3 条）硬性拦截治标不治本，希望改成无压静默自动优化、自动合并，无需硬限制也能大幅减少用户做决策 | 睡前整合把大量非逐字对话偏好打成 `staged`、48 小时复测演进与高相似无冲突条目仍待人工确认，并用每日 3 条硬上限强行截断丢弃超额项 | 全面升级「三色静默自治」引擎并取消每日条数硬截断：(1) **绿灯静默生效**（重复印证偏好、48h 独立复测自动演进、≥0.82 无极性/符号冲突安全自动合并，全部带无损撤销快照）；(2) **黄灯静默观察池**（单次弱推测落入 `tentative` 不打扰用户，二次印证自动转正绿灯、14 天未复现自动过期）；(3) **红灯真冲突才浮出**（仅极性矛盾或触及锁定记忆进入待确认，并支持主教练在对话中顺口一句化解）；学习 DNA 保持纯自动派生零审批 | **告别「批公文式」记忆审批**：有把握的静默生效与合并、拿不准的暗中观察自演进或自过期、只有真正自相矛盾才顺口问你一句，彻底去掉死板的每日硬上限，越用越懂你却零维护负担 |
| 24 | 用户反馈 | 学习路线与星图页面名词「GPT 味过重」（`待开始验证`、`五维证据环`、`能力证据`、`能力实测`、`可追溯学习证据`、`待诊断`、`先修`），普通用户需要额外理解专有名词含义；路线节点标题还带着整串文件夹路径和 `.docx` 后缀 | 前后端学习路线与星图组件沿用了内部评审架构术语，未做面向学习者的直白化文案打磨，自动路线标题未剥离目录前缀与扩展名 | 全站学习路线、节点抽屉、星图图例与后端状态标签统一「说人话」：`待开始验证`→`待开始`、`五维证据环`→`掌握进度环`、`能力实测/能力证据`→`掌握进度/掌握情况`、`可追溯学习证据`→`练习记录`、`暂无实测证据`→`还没测过`、`待诊断/待实测`→`未测`、`先修`→`前置`；自动清洗节点标题目录与文件后缀 | **告别晦涩 AI 黑话，界面一眼看懂**：学习路线与星图全面换成大白话，不用学“五维证据环”也能秒懂学到哪、还差啥 |
| 25 | 用户反馈 | 教练回复里部分数学公式未渲染，直接裸露 `(a\ge b)`、`(a\le b)`、`(\le)`、`(\ge)` 等原始 LaTeX 代码 | 模型输出了标准 LaTeX 括号定界符 `\(...\)` / `\[...\]`，而 `proseSanitize.ts` 未提前转成 `$...$` / `$$...$$`，被 Markdown 解析器当成转义括号吃掉反斜杠后跳过 KaTeX 渲染 | 在 `frontend/src/ui/proseSanitize.ts` 新增安全数学定界符归一化（严格跳过围栏代码块与行内代码），自动把 `\(...\)` 转为 `$...$`、`\[...\]` 转为 `$$...$$`，兼容紧邻中文标点，历史消息与新流式消息即时生效 | **数学公式全格式零漏渲**：无论模型输出 `$...$` 还是 `\(...\)`、`\[...\]`，高中到大学数学符号与公式统统丝滑渲染 |
| 26 | 用户反馈 | 知识星图把大量试卷题干碎片与非知识点（`单选题`、`多选题`、`故选`、`一定成立的是`、`对于C`、`高二某中学`、`知识点二`、`性质2`）误抽成 70 个待确认节点，逐个点“不是知识点”极其繁琐 | `concept_graph_service.py` 的 `_ALIAS`（任意 `xxx（...）`）与 `_DEFINITION`（任意 `xxx：...`）启发式正则无题型/题干/学校/占位符过滤，且前后端缺少批量清理待确认节点的接口与 UI | (1) 源头升级 `_extract_candidates` 严格准入守门，拦截题型标签、选项残片、学校考卷头、填空占位与纯编号；(2) 新增 `POST /api/concepts/batch-review` 与星图「批量整理」浮层面板，支持筛选勾选批量设为「不是知识点」、批量确认及「一键清空待确认」 | **知识星图更干净、批量整理一秒清屏**：自动屏蔽试卷题型与残缺题干，再也不怕导入教辅炸出几十个废节点；支持多选或一键清空待确认 |
| 27 | 用户反馈 | 上传 Word（`.docx`）教辅讲义后，里面的 MathType 数学公式、彩色标题块、`02 思维导图` 配图与复杂排版大面积丢失（正文变成 `数学符号“”“”“”`、表格公式列全空）；同时希望 Word/PDF 展示与原件完全一致、上传 MD 保持原样不改内容、且 AI 模型能看懂 Word/PDF 里的配图 | (1) `file_extract.py` 的 `_extract_docx` 只读 `python-docx` 纯文本，彻底忽略 729 个 MathType OLE2（MTEF v5）公式、OMML `<m:oMath>` 公式与 `<w:drawing>` 图片；(2) `MaterialReader` 把 `.docx` 当纯 Markdown 渲染，未走原版页面保真预览；(3) 用户上传 `.md` 被 `stripLeadingTitle` 静默剥离了首行标题 | (1) 展示层原版保真：`backend/Dockerfile` 引入轻量 `libreoffice-writer-nogui` + 中文字体，新增 `GET /api/materials/{id}/preview-pdf` 缓存原版 PDF，`MaterialReader` 对 `.docx` 默认用 `PdfCanvasViewer` 呈现与 Word 完全一致的原版排版（可一键切回提取文本）；(2) AI 理解层补齐 `docx_rich_extract.py`：纯 Python 解析 OMML + MathType OLE2 MTEF v3/v5 转 LaTeX，并提取 `<w:drawing>` 插图至 `docx_images/` 接入 `material_image_service`，让主教练直接读懂公式与配图；(3) 用户上传 `.md` 保持原汁原味不裁标题不篡改正文 | **Word 教辅原版 1:1 还原 + 700+ 公式与配图全识别**：上传 Word 自动按原件排版展示，彩色表格、思维导图、MathType/OMML 数学公式零丢失；AI 教练也能直接读公式、看原图；上传 MD 文档保持原样不动你一字 |
| 28 | 站长需求 | 希望知识星图不仅源头规则约束更严格，还能让 AI 自动介入语义判断哪些是真正的知识点、哪些不是知识点，避免技术文档、笔记模板和跨学科资料继续污染星图 | 旧版 `_INLINE` 会把 Markdown 里的任意 `**加粗**` / `` `代码` `` 全部抽进星图，导致线上账号积压数百条如 `本次状态`、`练习方式`、`questions.json`、`为什么必须做混合检索`、`模板 A` 等非知识点；纯正则无法跨学科做语义判断 | 落地「严格规则 + AI 自动裁判」双层净化：(1) 收紧 `concept_graph_service.py` 源头约束（仅抽取显式定义型加粗、严控中文长度与单篇上限、拦截问句/模板/目录拼接/文件名/泛元词）；(2) 新建 `concept_ai_triage_service.py`，先 0 Token 规则快筛再批量调 AI 语义判别（高把握自动确认并补一句通俗定义、非知识点自动过滤、边界模糊留待人工，全程写入可逆审计且绝不改动已人工审核项）；(3) 资料上传产生候选后后台静默自动入队执行，同时在星图「批量整理」浮层顶部新增一键「AI 智能筛查」立即净化历史待确认节点 | **知识星图升级 AI 自动把关**：上传资料后先硬规则去噪、再由 AI 静默逐条判断真伪知识点并自动补全一句话释义，告别满屏目录与碎句，历史积压也能一键智能清干净 |
| 29 | 站长需求 | 排查线上蒸馏效果时发现，资料包里的 `校验结果.json`、`verification.json`、`questions.json`、`自测记录模板.md`、`README.md`、`按书籍章节查题.md`、`AI-学习与自测指南.md` 等非学科正文也被无差别送去蒸馏，既白烧 Token 又挤占队列，需要建立「值不值得蒸」的准入门槛 | 旧版蒸馏入队与执行层只检查 `len(text) >= 120`，对数据配置文件、空白记录模板、纯链接目录索引页、工具流程说明和书籍封面/版权/参考文献页毫无甄别 | 新建零成本纯 Python 守门模块 `distillation_worthiness.py`，综合文件类型、正文密度、占位符比例、相对链接表占比与流程元语句自动识别 7 类低价值内容（明确保留有实质正文的 `前言/后记` 与正文 HTML 绝不误杀）；全链路接入单篇/章节/文件夹入队与进度展示，不值得蒸的文件自动跳过并明示原因，同时保留用户一键「仍要蒸馏」手动覆盖权 | **蒸馏更聪明、绝不白烧 Token**：导入整包资料自动跳过 JSON 配置、空白模板、目录导航页与版权/参考文献，把算力和额度全部留给真正值得学的核心章节，还支持一键「仍要蒸馏」随时覆盖 |
| 30 | 站长反馈 | Word 与 PDF 原版预览一打开就感觉「歪了」、右侧文字和照片被裁掉一截；且展示框里一次只渲染一页，翻页必须反复点顶部按钮，没法直接上下滑动阅读 | (1) `PdfCanvasViewer.tsx` 默认初始缩放写成了 `1.1`（110%），叠乘在满宽 `fitScale` 上导致画面恒定比容器宽出 10% 并向右溢出裁切；阅读容器宽幅固定 `44rem` 且缺少全屏切换；(2) 原版预览器采用单画布切页模式，未渲染纵向连续多页流 | (1) 默认缩放改为 `1.0` 精准 100% 居中适配容器宽度，原版 PDF/Word 模式自动扩宽主阅读区至 `58rem`，并在工具栏新增「全屏阅读」切换（支持 `Esc` 退出）；(2) 重构 `PdfCanvasViewer` 支持展示框内多页纵向连续滑动（工具栏常驻顶部、`IntersectionObserver` 懒渲染 + 窗口化防大文件爆内存、滑动实时同步页码与「让教练看当前页」、点按钮/目录平滑滚动跳转） | **Word / PDF 原版预览居中不裁边、直接上下滑着看、一键全屏看大图**：彻底告别右侧被截断和疯狂点翻页按钮，A4 简历、26 页数学讲义与多栏研报打开即居中满宽，触控板/滚轮丝滑连续翻页 |
| 31 | 站长需求 | 遇到不想蒸馏的资料时，进度条上只有 `排队中 / 蒸馏中`，找不到取消按钮，无法随时叫停 | 前后端缺少蒸馏任务取消接口、执行中竞态丢弃保护及进度条取消入口 | 新增 `POST /api/materials/{id}/distillation/cancel` 与文件夹取消接口，支持立即中止 `pending` / `running` 任务并在 LLM 回写前核验取消标记防止结果回填；前端单篇、章节与文件夹进度条统一新增「取消」按钮，取消后不再自动重试并支持随时点「重新蒸馏」 | **知识蒸馏想停就停**：排队中或蒸馏中一键取消，不会偷偷继续跑完或自动重启，完全掌控自己的模型额度 |
| 32 | 站长需求 | 导入整本书或多篇资料时，希望支持多章节/多文档并发蒸馏以大幅提速 | `run_due_chapter_distillations` 原为逐条串行 `await`，且每轮仅处理 `limit=2` 条后需等待下一个 60 秒轮询周期 | 升级自适应并发蒸馏引擎：云端 API 默认 3 并发（可配 1～8）同时蒸馏不同章节/文档，单轮拉取扩容并自动续排消除 60 秒空等；检测到本地 Ollama / loopback 自动降为 1 串行防显存 OOM 与集体超时，遇限流退避自动降速 | **多文档与全书蒸馏提速 3～5 倍**：云端模型自动开启多章节并发加速，本地 Ollama 智能串行护航不爆内存，导入一整本书也能很快蒸完 |
| 33 | 站长反馈 | 资料蒸馏完成后进度卡片依然横在原文上方占空间；且如果某份资料跑得太快来不及取消、事后不想让教练/出题用它的蒸馏结果，没有「停用/清除结果」功能 | `BookDistillationBar` 始终在阅读区上方直接展开渲染；缺少针对已落盘 `MaterialDistillation` 的停用接口与防自动重蒸哨兵 | (1) 在资料操作栏新增轻巧胶囊开关（`✓ 已蒸馏 · N 卡`），已完成/已跳过/已停用/已取消状态下**默认隐藏**大卡片零占空间，点击胶囊随时展开或收起，仅在蒸馏中/排队中默认展开；(2) 新增 `POST /api/materials/{id}/distillation/disable` 与面板内「不用此结果」按钮，一键将已蒸馏结果置为 `disabled`（教练/出题/备课/闪卡立即不再引用）且后台永不自动重蒸，支持随时「重新蒸馏」 | **阅读区零干扰 + 蒸馏结果随时可撤回**：蒸完自动缩成顶栏一枚小胶囊把屏幕还给正文；哪怕已经蒸完也能一键「不用此结果」，绝不强迫使用 |
| 34 | 站长反馈 | 点击「导图与导读」加载章节和思维导图时，页面只孤零零显示一行纯黑文字 `正在提取章节...`，不够美观也不够直观 | `MaterialWorkspacePanel.tsx` 在 `preparing` 状态只渲染了无样式的 `<p>正在提取章节…</p>` | 设计 macOS 玻璃质感品牌化加载卡片：居中呈现带双弧流光旋转环的 Maieutor `<BrandMark>` 标志、渐进式流光进度条 + 实时用时、三阶段大白话步骤条（梳理文档结构 → 提炼知识脉络 → 绘制导图与导读）与底部轻呼吸思维导图骨架预览 | **「导图与导读」加载质感焕新**：品牌 Logo 光环动画 + 分步进度条 + 导图呼吸预览，等待过程既赏心悦目又一眼看清走到哪一步 |
| 35 | 站长需求 | 本地高配机器或局域网大模型算力足够强，希望后台蒸馏并发数不要在代码里写死，能在设置里按需自己调节 | 并发数仅通过服务端环境变量控制，未提供用户级设置入口 | 复用 `system_settings` 零迁移持久化用户级并发偏好，新增 `GET/PUT /api/ai-settings/distillation` 接口，并在「设置 → AI 模型与检索」加入「后台知识蒸馏并发数」选择项（自动适配或手动 1～8 并发），本地强机与云端用户都能按需拉满速度 | **蒸馏并发数由你做主**：默认智能适配（云端 3 / 本地 1），高配本地显卡或局域网服务也能在设置里一键调高到 4～8 并发 |

---

## v2.5.2（2026-12-26）— 本地大模型蒸馏全面畅通、资料库自然排序与思维模型潜移默化演进

- **发布标签**：[`v2.5.2`](https://github.com/wlohf/Maieutor/releases/tag/v2.5.2)
- **详细技术文档**：
  - [后台蒸馏加固、本地 Ollama 适配与资料库排序方案](./2026-12-26-distillation-hardening-and-material-sorting.md)
  - [自动学习 DNA 提纯、跨章习惯迁移与思维模型潜移默化演进方案](./2026-12-26-auto-learner-dna-habit-transfer-and-mental-model-evolution.md)
  - [v2.5.2 正式发布说明](../../../release-notes-v2.5.2.md)

### 一、来自社区真实用户的深度痛点（本地 SQLite + Ollama Qwen3.5 场景）

| # | 问题现象（用户痛点） | 真实根因 | 解决思路与落地方式 | 宣传 / 复盘亮点（可直接摘用） |
|---|---|---|---|---|
| 1 | 桌面端本地 SQLite 模式下，点击知识蒸馏永远卡在「排队中 20%」不干活 | `main.py` 在 SQLite 下强制开启 `retry_only=True`，`coach_idle_digest_worker.py` 把三类已入队蒸馏任务一并关在 `not self.retry_only` 内 | 将已队列化、零锁设计的蒸馏任务与旧聊天全库扫描解耦，使本地桌面版正常消费蒸馏队列 | **本地桌面版知识蒸馏彻底跑通**：零外部云依赖，SQLite + 本地 Ollama 整本书自动蒸馏不再卡死 |
| 2 | 删除旧资料后，306 条「幽灵任务」长期堵在队列头部，新资料要空转几小时 | 删资料逻辑未级联清理 `agent_jobs` 中对应的 pending 蒸馏任务，且 `not_found` 占用每轮 `limit=2` 名额 | 删除资料时同步取消残留 pending 任务；队列消费遇 `not_found` 跳过但不消耗批处理名额 | **队列自洁不空转**：删除旧资料即刻释放后台算力，新导入章节优先处理 |
| 3 | 后端重启后正在跑的蒸馏任务永久卡死在 `running` 状态超过 8 小时 | 抢占任务未写入 `lease_expires_at` 租约，重启或巡检时缺乏超时僵尸任务自动回收 | 引入可配置租约 `lease_expires_at` + 启动/周期双层超时回收机制（兼容历史无租约僵尸任务） | **断点自愈不断链**：意外关机或重启服务后，中断的蒸馏任务自动恢复续跑 |
| 4 | 连续失败触发冷却或预算触顶后，后续排队资料被标成 `completed` 永久丢失 | 写回状态把 `skipped` 一刀切标为 `completed`，吞掉了临时退避任务 | 严格区分「永久跳过」（`not_found`/`too_short`）与「临时延后」（`backoff`/`budget_exhausted`/`no_provider`），临时延后保持 `pending` 并推迟重试 | **任务不静默丢失**：限流或临时波动后自动延后补跑，整本书 28/28 篇稳步落盘 |
| 5 | 本地 Qwen3 / Qwen3.5 思考模型频繁截断报错 `IncompleteResponse` | 未将 `qwen3/3.5` 识别为思考模型 + `ModelProfile.thinking` 字段读取笔误 + 1800/4096 两道隐性输出天花板卡死思考过程 | 补全常见本地思考模型识别；确立**体验优先、用户做主**原则——尊重用户在设置中配置的上下文与最大输出，默认思考预算提至 16K，并支持 `reasoning_effort="none"` | **原生适配本地思考模型，不替用户「瞎省钱」**：充分尊重用户自配输出上限，Qwen3.5/DeepSeek-R1 长章节蒸馏一次跑通 |
| 6 | 本地 Ollama 思考模式下 15s/120s 超时频繁中断、每日 30 次预算一天写一本就触顶 | 云端保守超时与每日限额直接套在了零成本本地模型上 | 为本地 Ollama 独立放宽超时（交接 90s / 蒸馏 420s）与每日预算（2000 次 / 2000 万 token），全项支持环境变量配置 | **本地算力零束缚**：导入整本 28 章教材当天跑完，告别无意义的本地限流 |
| 7 | 后台任务报错完全无日志可见；本地小模型改了一个标点就被整篇打回 `needs_review` | 应用日志未在启动阶段统一挂接；原文引用校验未对中英文标点与空格做宽容归一化 | 补齐应用级日志初始化（脱敏安全）；原文校验增加 Unicode NFKC + 标点/空白归一化兜底（≥6 字） | **更懂本地小模型**：既守住防幻觉底线，又不再因全角/半角标点误杀高质量笔记 |

### 二、站长体验自查 & 核心产品力演进

| # | 问题现象 / 产品思考 | 真实根因 | 解决思路与落地方式 | 宣传 / 复盘亮点（可直接摘用） |
|---|---|---|---|---|
| 8 | 资料库导入 `001`/`002` 或 `1.`/`2.`/`10.` 章节后顺序是乱的，且不同文件夹需求不同 | 列表排序缺少自然数字/中文章节号解析，也没有按文件夹维度持久化的排序设置 | 默认启用自然排序（支持 `001`、`1.`/`10.`、`第2章`/`第10章`、`A→Z` 与中文拼音）；参考 Obsidian 上线三组六项排序菜单，支持**单文件夹独立排序 + 数据库持久化跨端同步** | **像 Obsidian 一样顺手的资料排序**：导入整套课程/教材自动按章节号排齐，每个文件夹还能记住自己的排序习惯 |
| 9 | 含前言（如 `00-前言.md`）或历史占位章节的文档打开提示「暂未定位到可读章节」 | 历史占位章节劫持了学习路线，且前言类非数字章节被目录过滤误伤 | 跳过占位章节直接回退真实正文；放行有实质正文的前言/绪论（同时保留对纯目录页/版权页的过滤） | **开卷即学不卡壳**：导入书本前言、绪论与零散笔记也能一键进入学习起点 |
| 10 | 章节标题末尾露出 `{.unnumbered}` / `{-}` 等陌生符号，用户看不懂 | Pandoc / Quarto 导出的 Markdown 标题属性原样透传到了阅读器与导读页 | 前后端统一剥离标题末尾 `{.unnumbered}`、`{#...}`、`{-}` 等排版元数据 | **干净的阅读视觉**：自动清理 Markdown/电子书导出残留的源码标记 |
| 11 | 切换到「导图与导读」时，页面顶部标题栏和按钮重复堆叠 5 份 | 同级 `<header>` 与工作区面板共用了相同的 React `key={material.id}` | 为同级分支加上语义前缀 `key`（`head-` / `workspace-` / `editor-` / `pdf-`） | **丝滑切换阅读与导读**：消除视图切换时的异常重绘与头部堆叠 |
| 12 | 记忆提纯依赖手动点按钮；未聊几句就弹「立即提纯」空烧 AI；第 1 章确立的学法到第 2 章又得重说；用户思维容易固化 | (1) 前端未达门槛仍露按钮且后端 `force=True` 绕过 8 轮门槛；(2) 低风险 `style` 习惯大量卡在待确认且跨章召回依赖字面重合；(3) DNA 未吸收错题/测验/误区等负向反馈，也缺少思维模型升级引导 | **方案 A 零噪音门槛**：未达 8 轮有效互动直接隐藏 DNA 卡片与导出，后端拦截空跑；**快通路**：低风险风格习惯经极性防翻转校验后自动生效并标注「跨章自动沿用」（可一键停用）+ 全局 `habits` 槽位；**深通路**：正/负向反馈（对话、纠偏、错题、测验失分、评估亮点/缺口）自动驱动 DNA 提纯，新增**「思维模型潜移默化升级」**并注入主教练、自动备课与反剧透章节测验 | **越学越懂你，还会悄悄帮你打破思维定式**：聊得不够绝不瞎总结打扰；习惯一次说清跨章自动沿用；把每一次踩坑与错题都变成下一章讲解和测验的隐形养分，先顺着你的节奏讲透，再借反例和边界对照潜移默化拓宽思维模型 |

### 三、适合发社区 / 公众号的一段式宣传摘要

> **启问 Maieutor v2.5.2 发布：把「本地大模型体验」与「越学越懂你的跨章迁移」彻底打通！**
> 1. **本地 SQLite + Ollama（Qwen3 / Qwen3.5）全链路跑通**：根据真实社区用户的深度压测反馈，一口气修完本地队列锁死、删资料幽灵堆积、重启僵尸任务、退避吞任务、思考模型截断与本地限流 7 大顽疾——不再替本地用户「瞎省钱」，充分尊重你在设置里配好的上下文与输出上限，整本 28 章教材稳步跑完 100% 校验落盘。
> 2. **Obsidian 级资料库自然排序**：支持 `001`/`1.`/`10.`/`第2章`/`A→Z` 自然排序与编辑/创建时间排序，更支持**每个文件夹独立记住自己的排序方式**并数据库跨端同步。
> 3. **全自动学习 DNA + 跨章习惯迁移 + 思维模型潜移默化升级**：没聊够 8 轮绝不露无意义按钮、绝不空烧 AI；第 1 章说过的学习偏好自动跨章沿用不用再重复；系统把你的正向亮点和每一次错题/误区/测验失分自动汇聚进后台，在下一章讲解、自动备课和防剧透测验里先顺着你的节奏切入，再用边界反例潜移默化帮你打破固化思维模型。
