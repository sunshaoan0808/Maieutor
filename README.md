<div align="center">

# 启问 · Maieutor

**不替你学，教你会学** · *Learn how to learn*

启问（Maieutor，原名 Mnemox）是一款开源、可自部署的 AI 学习教练，把资料、计划、专注、复习与复盘连接成可追溯的学习闭环。启问 V2 以带来源版本和证据定位的 Claim 为知识层核心：SQL 保存规范事实，检索与图投影可以重建，自动抽取和语义归一遵守人工审核、用户隔离与安全降级边界。这里保持耐久的产品总览，不记录容易变化的阶段完成情况。

[![Python](https://img.shields.io/badge/Python-3.10+-blue?logo=python)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-green?logo=fastapi)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-18-61dafb?logo=react)](https://react.dev)
[![TypeScript](https://img.shields.io/badge/TypeScript-5-blue?logo=typescript)](https://typescriptlang.org)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)

[快速开始](#快速开始) · [系统架构](#系统架构) · [核心功能](#核心功能) · [体验亮点](#体验亮点) · [安全与部署提示](#安全与部署提示) · [公网部署](docs/deployment.md) · [技术栈](#技术栈)

</div>

## 名字的由来

「启」取自《论语·述而》「不愤不启，不悱不发」；**Maieutor** 源于苏格拉底的“产婆术”（*maieutics*）。二者都强调通过提问与启发，帮助学习者自己建立理解，而不是替代思考。**不替你学，教你会学**。

---

## 文档维护

- [文档导航](docs/README.md) 是文档入口与导航结构的权威来源。
- [路线图](docs/roadmap.md) 是当前 Phase/Stage 状态、执行顺序、完成标准与冻结清单的权威来源。
- [技术基线](docs/technical.md) 是当前代码实现、运行边界与维护约定的权威来源。
- [需求基线](docs/requirements.md) 维护产品需求范围。
- [动态用户理解与连续辅导方向](docs/superpowers/specs/2026-09-28-dynamic-user-understanding.md) 是已确认的后续产品方向：开放发现行为假设，依据样本、情境、反例与时间变化持续评估；[实施计划](docs/superpowers/plans/2026-09-28-dynamic-user-understanding-plan.md)拆解任务，状态以路线图为准。
- [进度文档](docs/progress.md) 汇总版本、验证证据与已知限制；涉及 Phase/Stage 状态时以路线图为准。
- 当前架构决策（2026-08-03，混合 RAG / 概念图谱 / 时态记忆 / 学习者模型）：`/docs/superpowers/specs/2026-08-03-learning-intelligence-foundation-architecture.md`
- 笔记、上下文与记忆边界（2026-08-13，三层逻辑存储 / 三阶段检索）：`/docs/superpowers/specs/2026-08-13-note-context-memory-architecture.md`
- 检索生命周期与质量决策（2026-08-22，资料投影 / 质量门禁 / Qdrant no-go）：`/docs/superpowers/specs/2026-08-22-retrieval-lifecycle-quality-adr.md`
- SQL 时态记忆生命周期决策（2026-08-23，事实冲突 / 用户审核 / 自动失效 / 纠错删除）：`/docs/superpowers/specs/2026-08-23-temporal-memory-lifecycle-adr.md`
- 历史架构决策（2026-07-26，部分仍有效）：`/docs/superpowers/specs/2026-07-26-knowledge-layer-context-substrate-agent-architecture.md`
- 功能更新记录：`/docs/updates/README.md`
- 日常功能新增、优化和修复，统一记录到 `docs/updates/` 下的周期文档中，默认按周拆分，避免长期堆积在单一说明文件里。

---

## 项目背景

市面上的 AI 学习工具大多停留在「问答」层面——你问它答，但它不记得你上次学了什么，不知道你在哪个知识点反复出错，也不知道你最容易在什么时候放弃学习。

这个项目尝试解决一个更核心的问题：**AI 如何基于用户真实的学习行为数据，给出真正个性化的干预？**

出发点来自备考经历中的观察：
- 学习计划制定容易，但三天打鱼两天晒网是常态
- 番茄钟用了，但不知道自己哪个时段效率最高
- 错题本记了，但不知道哪些知识点是真正的薄弱项
- AI 每次对话都是「失忆」状态，无法给出基于历史的建议

---

## 核心问题与解法

| 问题 | 解法 |
|---|---|
| AI 不了解用户 | 用户画像系统：从行为数据自动计算专注度、坚持度、最佳学习时段 |
| AI 对话无记忆 | 双层记忆：Episodic 记忆（对话摘要）+ Semantic 记忆（长期事实提炼）|
| 学习资料利用率低 | RetrievalRouter：资料自动分块，Chroma + SQL keyword 混合召回，更新/删除可恢复且引用可追溯 |
| 无法追踪学习行为 | 事件追踪系统：记录每一次番茄钟、答题、复习的行为数据 |
| AI 配置容易出错 | AI Provider 设置：场景路由、RAG Embedding、自定义中转、联网搜索、token 上限和可读错误提示 |
| 最新信息不稳定 | Tavily 优先搜索 + DuckDuckGo / Bing 最终兜底；没有搜索 Key 也能保留基础联网能力 |

---

## 系统架构

```mermaid
flowchart TB
    Desktop["Electron Windows 壳"] --> UI["React + TypeScript 学习工作台"]
    UI -->|REST / SSE| API["FastAPI 领域 API"]
    API --> Domain["学习 / 对话 / Agent / Coach"]
    Domain --> SQL[("SQLite / PostgreSQL\n规范数据、事件、证据与版本化投影")]
    Domain --> Router["RetrievalRouter\n资料 / 笔记 / 概念 / 记忆 / 学习状态"]
    Router --> Notes["ContextStore\n笔记 SQL 关键词检索"]
    Router --> Materials["资料投影\nChroma + SQL keyword + RRF"]
    SQL --> Materials
    Domain --> AI["多模型路由与联网搜索"]
    SQL --> Learner["LearnerModel / FSRS\n可重算状态与复习调度"]
```

SQL 与原始文件是规范来源；Chroma、图存储和运行时 checkpoint 都只能作为可重建投影。默认图后端为 SQL。Neo4j 已作为可选图后端接入关联查询、学习路径、投影重建和 SQL 回退；Graphiti 已接入独立、默认关闭的时态记忆实验接口，不替代日常聊天与 Coach 的 SQL 记忆主链。两者的 Python SDK 随标准后端依赖安装，图服务仍需显式配置并启用，详见[后端图功能说明](backend/README.md#可选图功能neo4j--graphiti)。Qdrant 保留为可选评测依赖，LangGraph 不属于当前运行时。

---

## 数据从哪里来

系统通过 `EventTracker` 在每个用户操作节点埋点，将行为数据写入 `learning_events` 表：

```python
# 事件类型举例
EventType.POMODORO_COMPLETE    # 完成一个番茄钟
EventType.POMODORO_INTERRUPT   # 中断番茄钟（专注度信号）
EventType.QUESTION_WRONG       # 答题答错（薄弱点信号）
EventType.STUDY_START / END    # 学习会话开始/结束
EventType.REVIEW_COMPLETE      # 完成一次复习
```

每条事件记录：事件类型、发生时间、持续时长、关联资料/章节、会话 ID。

`ProfileService` 每小时自动从原始事件聚合计算用户画像，结果持久化到 `user_profiles` 表，并在每次 AI 对话时注入 system prompt。

---

## 核心功能

### 1. 学习行为事件系统
- 全链路行为埋点：番茄钟、答题、复习、笔记、AI 交互
- 时序数据存储，支持按时间窗口聚合分析
- 事件分类：`study` / `practice` / `review` / `goal`

### 2. 用户画像自动计算
- **专注度评分**：番茄钟完成率 vs 中断率
- **坚持度评分**：连续学习天数、断档频率（三天打鱼指数）
- **自控力评分**：每日计划执行完成比
- **最佳学习时段**：基于时间段内完成番茄钟数量分布
- **薄弱知识点**：错题本高频知识点 Top 10
- 画像自动注入 AI system prompt，实现真正个性化回复

以上画像属于现有聚合与规则能力。后续将按[动态用户理解方向](docs/superpowers/specs/2026-09-28-dynamic-user-understanding.md)增加带依据、适用条件和不确定性的候选规律及持续验证；按完成数量得到的活动时段不能直接证明学习效率，现有分数也不能作为永久特性。新增能力尚待实施与效果验收。

### 3. AI 教练记忆系统
- **Episodic 记忆**：对话摘要，带时间衰减（久远记忆权重降低）
- **Semantic 记忆**：从对话中提炼长期事实（学习偏好、目标、薄弱点）
- **可审计声明**：人工与自动记忆保留来源、有效时间、审核状态、规则/模型版本和修订关系；自动证据不复制聊天全文
- **事实冲突与审核**：相同事实键同时只能有一条已确认声明；自动矛盾候选必须经过用户确认，原事实在确认前保持生效
- **纠错与生命周期**：用户修订保留原因与完整替代链；到期事实自动退出聊天、Coach、Agent 和画像，删除同步清理派生内容
- **画像上下文注入**：每次对话携带用户历史画像数据

### 4. AI 对话工作区
- 根路径和 `/conversations/:conversationId` 都能直接恢复指定历史对话，刷新页面不会丢失当前上下文
- 左侧会话栏支持新建、搜索、按时间分组、置顶、重命名、项目筛选和项目资料管理
- 支持流式回复、会话持久化、学习会话聊天记录同步、对话摘要、长期记忆提取、错题自动检测和学习事件追踪
- 流式回复后处理采用分阶段提交：摘要、记忆、反思、错题检测、事件追踪中某一步失败时，不会连带回滚已保存的聊天内容；后处理在回复落库后于后台执行，不延迟回复结束，用户断开连接也不会中断
- 聊天输入区支持模型覆盖默认路由；开启联网搜索后，可选择 Tavily、供应商 hosted search、专用搜索总结或本地兜底搜索
- 自动模式会在配置 Tavily Key 时优先使用 Tavily；没有 Key 或搜索链路失败时，DuckDuckGo / Bing 会作为最终兜底
- `RetrievalRouter` 统一融合当前用户的资料、笔记、概念、记忆和学习状态；笔记通过 `ContextStore` 保留来源、检索模式和 SQL 关键词降级
- 聊天中的自然语言写入会先生成可编辑草稿，再由用户确认写入笔记、目标任务或当天计划

### 5. RAG 知识库
- 支持 PDF / Word / Markdown / TXT 格式资料上传
- LlamaIndex 自动解析 + 章节结构化
- ChromaDB 向量 + SQL 分块关键词 + RRF 融合，AI 回答自动检索相关章节
- 意图识别：对话中自动判断是否需要检索资料库
- **容错降级**：embedding 服务不可用时，资料创建、问答和分析不会 500；资料搜索自动回退到关键词检索
- 资料支持版本化投影、更新替换、删除墓碑、失败重试、按用户重建和离线检索质量门禁；Qdrant 已完成实验但不进入生产依赖
- 资料正文自动抽取待审核的概念、别名、来源摘录和先修关系；资料更新/删除同步清理过期图谱证据
- `/mastery` 支持概念确认、改名、别名、合并、删除、先修缺口与来源下钻；学习建议解释到期复习、先修补缺、错误变式和活跃目标

### 6. 多 AI 提供商支持
- OpenAI（GPT-4o / GPT-4）
- Anthropic Claude（Claude 3.5 Sonnet）
- Google Gemini
- DeepSeek / Qwen
- OpenAI-compatible 自定义中转
- 运行时切换，无需重启；支持按聊天、错题检测、复习、Agent、RAG Embedding 等场景分别指定模型
- AI 设置页支持模型搜索、连接测试、供应商删除、激活供应商自动接管和路由引用清理
- 每个 AI Provider 可配置上下文 token 上限和输出 token 上限；长对话会优先保留当前问题与最近上下文
- 常见连接问题会转成可读提示：API Key 错误、模型不存在、额度不足、Base URL 填错、返回非 JSON 或非 OpenAI-compatible 聊天格式

### 7. 联网搜索设置
- 可在 AI 设置页集中管理联网搜索策略：`auto`、供应商 hosted search、Tavily、应用层搜索、DuckDuckGo / Bing 兜底
- Tavily 支持 API Key 加密保存、搜索深度、结果数、chunks、超时和 fallback 开关
- DuckDuckGo / Bing 不需要额外 Key，用作无 Tavily Key 或其他搜索失败时的最终兜底
- 搜索结果会带上来源 provider、评分和发布时间等元信息，方便检查回答引用

### 8. 学习工具集
- **番茄钟**：计时、统计、任务关联、离线同步；停止时记录原因（提前完成 / 临时中断 / 状态不好），自动纳入画像分析
- **间隔复习**：FSRS 优先、SM-2 降级，保留存量复习历史
- **错题本**：知识点归类、薄弱点追踪
- **学习目标（OKR）**：目标拆解、7日计划生成、自适应重规划
- **掌握度地图**：章节级学习进度可视化
- **笔记系统**：关联资料章节，支持 Vault 拉取同步；具备稳定文件身份、冲突候选、路径/软链接/大小/编码保护和用户可见跳过原因

### 9. 自定义 Prompt 管理
- 10 种学习场景独立 prompt：AI 教练、费曼学习法、苏格拉底提问、出题、错题分析、复习引导、走神关怀等
- `/prompts` 页面可视化编辑，一键恢复默认
- 聊天时按场景自动切换对应 prompt，用户自定义优先

### 10. 用户画像可视化
- 四维雷达图：自控力 / 专注度 / 坚持度 / 计划执行
- 24 小时学习热力图：直观显示你的高效时段
- 薄弱知识点 Tag 展示
- 一键刷新重新计算画像

### 11. 学习行为 EDA 报告
- `/eda` 页面提供最近 7 / 30 / 90 天学习趋势分析
- pandas + scipy 聚合学习时长、番茄钟完成率、任务完成率、时段效率
- ECharts 展示日趋势、小时分布、周内热力图、停止原因占比、能力雷达
- 自动生成图表解读、关键洞察和建议动作，便于复盘学习节奏

### 12. AI 主动干预
- `/intervention` 页面生成每日学习报告和推送文案
- 根据今日学习时长、待办积压、到期复习、任务完成率评估风险等级
- AI 失败时使用模板兜底，确保干预报告稳定可用

### 13. 自主学习 Agent
- `/agent` 页面聚合画像、长期记忆、今日任务、过期任务、到期复习、错题薄弱点和番茄钟状态
- 输出 `autonomy_level`、`readiness_score`、`risk_level`、`current_focus` 和下一步行动建议
- 支持三层稳妥自主路径：先生成行动草案，再由用户确认执行，最后把执行反馈写入记忆用于后续规划
- 内置规则 Planner 作为稳定兜底；可在页面中手动开启 LLM Planner 增强规划，失败、超时或无 AI Key 时自动回退，不影响核心功能
- LLM Planner 默认 12 秒超时，返回中会标记 `planner.source` / `planner.error`，便于排查是否触发规则兜底
- Agent 可只读查询笔记、资料、错题、长期记忆、用户画像、Agent 学习画像、今日任务和近期反馈
- `agent_learning_profile` 会沉淀 `traits`、`do_more`、`avoid` 等学习风格偏好，让建议越来越贴合用户
- 支持将部分低风险建议转成今日任务，例如最低可行计划、薄弱点专项、降低走神和节奏维持；其余建议保持跳转执行
- 聊天 system prompt 自动注入 Agent 简报，让 AI 在普通对话中也能主动提醒复习积压、任务补救和薄弱点专项练习
- 聊天里的自然语言写入会先生成草稿，再确认后真正写入笔记或目标任务；重复内容会自动标记并跳过
- 确认后的 Agent 写入会同步落到聊天历史里，方便后续切换会话、回看记录和分支编辑

### 14. Anki 风格记忆卡
- `/anki` 页面支持手动创建、CSV 导入导出、AI 批量生成卡片
- 当前复习间隔优先由 FSRS 计算，SM-2 作为降级路径；存量到期时间、间隔、简易系数和复习历史继续保留
- 已接入 IndexedDB 离线缓存和同步适配器

### 15. 个性化界面与系统设置
- 设置面板：主题、背景图、AI 供应商、联网搜索、token 上限、激励语录、提示词、系统更新
- 支持跟随系统 / 暖色 / 深色主题，自定义背景图和透明度
- 左右侧栏支持折叠和宽度调整；聊天区、会话侧栏、账户入口、设置弹窗和 AI 设置抽屉已统一为当前视觉风格
- 支持应用版本检查与自动检查间隔配置

---

## 技术栈

| 层级 | 技术 |
|---|---|
| 前端框架 | React 18 + TypeScript |
| 前端构建 | Vite |
| UI 组件库 | Ant Design |
| 数据可视化 | ECharts |
| 状态管理 | Zustand |
| 离线缓存 | Dexie / IndexedDB |
| Markdown 编辑 | Toast UI Editor / react-markdown |
| 后端框架 | FastAPI + Python 3.10+ |
| 数据库 ORM | SQLAlchemy 2.0（异步） |
| 数据库 | SQLite（本地）/ PostgreSQL（生产）|
| AI 编排 | 自研 Multi-LLM Router |
| RAG 框架 | RetrievalRouter + LlamaIndex + ChromaDB + SQL keyword / RRF |
| 向量嵌入 | OpenAI text-embedding-3-small |
| 文件解析 | pypdf + python-docx |
| 容器化 | Docker + Docker Compose |
| 数据库迁移 | Alembic |

---

## 体验亮点

如果你只是想快速判断项目是否值得试用，可以优先体验这几条主线：

1. **上传资料 → 对话问答**：上传 Markdown / TXT / PDF 后，在聊天中围绕资料提问，观察 RAG 检索是否能把回答锚定到自己的学习材料上。
2. **番茄钟 → 用户画像**：完成几次番茄钟并记录中断原因，再刷新用户画像，查看专注度、坚持度和高效时段是否开始变化。
3. **错题 / 复习 → 主动干预**：录入错题、创建复习任务后，到干预页面生成每日建议，观察系统是否能识别薄弱点和任务积压。
4. **Agent 页面 → 下一步行动**：打开 `/agent` 查看自主学习简报，尝试把低风险建议转为今日任务，并提交反馈，让下一轮建议更贴近你的学习状态。
5. **联网搜索 → 最新资料**：在 AI 设置页配置 Tavily Key，或不填 Key 直接测试 DuckDuckGo / Bing 兜底搜索，观察回答是否带有可检查的来源。
6. **自定义 Prompt**：在 `/prompts` 调整教练、费曼、苏格拉底等场景提示词，验证 AI 回复风格能否按你的学习偏好变化。

项目的核心不是“又一个聊天框”，而是把学习资料、行为数据、错题、复习、计划和 AI 建议串成一个闭环。

---

## 安全与部署提示

本项目默认更适合本地学习、个人服务器或小范围试用。公开部署前建议至少确认：

- `SECRET_KEY` 使用随机强密钥，生产环境不要使用默认占位符。
- `DEBUG=False`，避免在公网暴露调试信息。
- `CORS_ORIGINS` 只配置你的真实前端域名，不要使用 `*`。
- 不提交 `.env`、数据库文件、上传目录、ChromaDB 数据、日志或真实 API Key。
- 上传文件当前有扩展名、大小和 Content-Type 白名单校验，后端使用 UUID 文件名保存；公开服务仍建议增加反病毒扫描、速率限制和对象存储隔离。
- `MATERIAL_UPLOAD_MAX_MB` 默认 200MB，可按部署资源调整。
- `IMAGE_UPLOAD_MAX_MB` 默认 50MB，用于聊天图片、笔记图片和番茄背景图上传限制。
- Markdown 展示默认跳过原始 HTML，并对外链使用 `noopener`；如果后续引入新的 Markdown 渲染组件，也要保持同等安全策略。
- AI Provider Key 和 Tavily Key 可以通过环境变量或设置页配置；设置页保存的密钥会加密落库。
- 聊天、RAG、记忆和联网搜索上下文会按需发送给你配置的模型或搜索服务；多人部署时应评估 Key 的隔离、额度限制和审计需求。
- 公开 HTTPS 部署的 Caddy 与 Compose 配置见 [部署说明](docs/deployment.md)；公网版本不发布后端、数据库或文件卷端口。

---

## 此次更新说明

更新日期：2026-07-11

v1.3.0 重点将用户笔记接入聊天闭环，并完成当前项目状态、技术边界和发布流程的基线整理：

- **笔记上下文检索**：聊天会按当前用户、关键词和最近更新时间检索相关笔记，优先提供与当前问题匹配的摘录。
- **安全上下文注入**：检索结果经过不可信上下文包装和 1,800 字符预算限制；检索失败会自动跳过，不影响聊天、搜索、记忆和落库流程。
- **聊天证据提示**：流式接口新增笔记上下文 SSE 事件，前端会提示本轮已参考的笔记标题。
- **隔离与回归覆盖**：新增笔记检索排序、跨用户隔离、Prompt Injection 包装、指示器裁剪和聊天事件测试。
- **本地演示数据**：新增 `scripts/seed_showcase_account.py`，可初始化本地演示账号与学习闭环数据；仅限本地 Demo 使用。
- **文档基线**：新增需求、技术和进度文档，统一记录产品范围、工程结构、质量门槛和下一阶段优先级。
- **验证覆盖**：后端 `152 passed, 53 subtests passed`；前端 `19 passed files, 60 passed tests`、build、lint；桌面端 `21 passed`。
- **版本元数据同步**：后端、前端、桌面包、更新清单和发布脚本同步到 `1.3.0`。

上一轮更新日期：2026-06-30

v1.2.0 重点把 Agent 从“可用助手”推进到“目标驱动学习 cockpit”，并补齐 Coach、记忆、笔记证据和搜索质量闭环：

- **目标驱动 Agent cockpit**：Agent 页新增当前目标、今日最小行动、目标风险信号、相关笔记 / 错题 / 复习证据和行动草案入口。
- **双层记忆系统**：新增短记忆、长期记忆候选、Core Profile、记忆确认 / 锁定 / 忽略和可手动触发的学习流程。
- **自主 Coach Kernel**：新增 Coach 事件、nudges、偏好、免打扰、冷却、每日上限、桌面通知、技能注册和反馈学习统计。
- **笔记证据工作流**：笔记页新增编辑 / 预览 / 分屏模式、goal/task/material/review 关联、选中文本生成复习提示、生成任务和安全问 Agent 预览。
- **搜索质量与缓存**：新增搜索结果去重、质量增强、缓存表和 RAG 状态提示优化，降低重复搜索和引用不稳定。
- **桌面背景持久化修复**：自定义背景图走后端存储，番茄背景同步到桌面偏好，避免重启后回退；本地验证产物加入忽略规则。
- **验证覆盖**：新增 Agent 评测、Agent 记忆、Coach Kernel、目标上下文、学习事件、笔记检索、搜索缓存和前端服务测试。
- **版本元数据同步**：应用版本、前端包版本、桌面包版本、更新清单和发布脚本默认版本同步到 `1.2.0`。

上一轮更新日期：2026-06-22

v1.1.0 重点补齐了更适合公开试用的联网搜索和 token 预算配置：

- **Tavily 高质量搜索**：AI 设置页新增持久化搜索设置，可配置 Tavily API Key、搜索深度、结果数、chunks、超时和 fallback 开关。
- **DuckDuckGo / Bing 最终兜底**：没有配置 Tavily Key，或 Tavily、Grok/专用搜索、Responses hosted search、工具搜索失败时，会降级到无需 Key 的 DuckDuckGo / Bing 搜索。
- **搜索模式更清晰**：聊天支持 `auto`、供应商 hosted search、应用层搜索、Grok/专用搜索总结、Tavily 和本地兜底搜索模式。
- **搜索结果可追踪**：SSE 搜索结果事件会返回来源 provider、评分、发布时间等元信息，方便前端展示和问题排查。
- **AI token 上限设置**：每个供应商可配置上下文 token 上限和输出 token 上限；OpenAI / Claude / Gemini 会使用输出上限，聊天请求会按上下文预算裁剪较旧历史。
- **后续方向已归档**：搜索质量、token 预算和 Coach 自学习方向已被 2026-07-26 / 2026-08-03 架构决策吸收；当前执行顺序以 `docs/roadmap.md` 为准，不再维护独立的旧路线图。
- **版本元数据同步**：应用版本、前端包版本、桌面包版本、更新清单和发布脚本默认版本同步到 `1.1.0`。

上一轮更新日期：2026-06-07

本次文档同步了 1.0.8 围绕联网搜索、图片上传和番茄体验的修复：

- **Responses 联网搜索修复**：GPT / OpenAI-compatible 中转在流式对话中优先使用 Responses hosted `web_search`，请求形态与 Codex 使用方式保持一致：`tools: [{"type": "web_search"}]`、`tool_choice` 自动或按搜索意图强制触发、`include` 返回搜索来源。
- **联网搜索回退增强**：hosted `web_search` 不支持时，自动回退到 Responses function tool；再不支持时回退到 Chat Completions 流式 tools + 启问 本地搜索工具。
- **自动搜索触发更稳**：用户明确表达“联网、搜索、最新、当前、today、latest”等意图时会强制触发联网搜索，普通问题保持 `auto`，避免不必要的搜索。
- **本地搜索兜底更可靠**：应用层 `web_search` 从单一 DuckDuckGo HTML 扩展为 DuckDuckGo、Bing RSS、Bing HTML 多级解析，减少无结果导致的降级失败。
- **图片上传与番茄背景图优化**：图片上传默认上限提升到 50MB；番茄背景图改为走后端图片接口保存和鉴权访问，不再依赖浏览器保存大体积 base64。
- **统计时长显示优化**：统计弹窗中的小时和分钟统一使用 `h` / `m` 紧凑格式。
- **版本元数据同步**：应用版本、前端包版本、桌面包版本、更新清单和发布脚本默认版本同步到 `1.0.8`。

上一轮更新日期：2026-06-06

1.0.7 同步了最近几轮围绕聊天、AI 设置、桌面发布和界面体验的修复：

- **联网搜索**：聊天输入区新增“联网搜索”开关；开启后，官方 OpenAI Provider 会通过 Responses API 调用内置 Web Search，OpenAI-compatible 中转可通过 Chat Completions tools 调用本地 `web_search`。
- **供应商边界提示**：DeepSeek、Qwen、Claude、Gemini 和 OpenAI-compatible 中转不会误走 OpenAI 内置联网搜索；工具调用不兼容时会回退到应用层搜索结果注入，并通过 SSE 返回搜索结果事件。
- **AI 错误信息优化**：API Key 错误、模型不存在、额度不足、Base URL 填错、返回 HTML/非 JSON、非 OpenAI-compatible 聊天格式等问题，会在聊天流、模型搜索和连接测试里显示更容易理解的中文提示。
- **AI Provider 管理修复**：默认供应商也可以删除；删除激活供应商时会自动选择剩余可用供应商接管，并清理场景路由引用，避免数据库外键失败或设置页卡死。
- **流式聊天持久化增强**：聊天内容保存与摘要、记忆、反思、错题检测、事件追踪分阶段提交，后处理失败不会连带回滚已经保存的用户消息和 AI 回复。
- **学习会话记录修复**：流式聊天同时绑定普通对话和学习会话时，会先校验当前用户拥有对应学习会话，再写入学习会话聊天记录。
- **多用户隔离测试补强**：新增 AI Provider 删除、路由清理、学习计划写入隔离等测试覆盖，继续收敛多人环境下的越权风险。
- **聊天工作区体验升级**：左侧会话栏、项目筛选、折叠窄栏、账户入口、设置弹窗和 AI 设置抽屉统一视觉样式；聊天主区域高度和滚动行为更稳定。
- **番茄专注任务升级**：番茄页新增可复用专注任务、待办集、任务卡、任务详情和任务级统计，支持长期学习任务复用。
- **右侧栏任务与布局同步**：右侧栏布局偏好统一同步到桌面稳定偏好和本地存储，今日任务可以直接勾选完成并同步目标任务完成时间。
- **桌面发布记录同步**：v1.0.5 增加 OpenAI 联网搜索；v1.0.6 优化桌面单实例和工作台体验；v1.0.7 增强 OpenAI-compatible 搜索、番茄任务和右侧栏持久化；v1.0.8 修复 Responses 流式联网搜索、图片上传和番茄背景图。

上一轮更新日期：2026-05-01

本次更新重点提升了公开试用前的稳定性、安全性和 Agent 个性化能力：

- **RAG 容错增强**：embedding 或向量库异常时，资料创建不再失败；资料问答、资料分析和章节大纲生成会回退到资料原文片段。
- **关键词 fallback**：`/api/materials/search` 优先语义检索，RAG 关闭、embedding 失败或无结果时自动回退当前用户资料标题/正文关键词搜索，保持原有数组响应兼容。
- **Agent Planner 稳定性**：LLM Planner 增加默认 12 秒超时，超时或异常时返回规则 Planner 结果，并在 `planner.error` 中暴露原因。
- **Agent 只读工具扩展**：新增查询长期记忆、用户画像、Agent 学习画像、今日任务、近期反馈等工具。
- **Agent 学习风格沉淀**：`agent_learning_profile` 新增 `traits`、`trait_items`、`do_more`、`avoid`、`trait_controls`、`locked_trait_values`。
- **上传安全限制**：资料上传默认限制 200MB，校验扩展名和 Content-Type，后端生成 UUID 文件名，超限返回 413。
- **生产配置保护**：生产环境弱 `SECRET_KEY` 会拒绝启动；`.gitignore` 补充数据库、Chroma、上传目录、env 和运行产物忽略规则。
- **验证覆盖**：已通过核心文件 `py_compile`、RAG fallback / Agent tools / traits smoke、Planner timeout 定向验证、上传限制与关键词 fallback smoke。

上一轮更新围绕「学习数据闭环」补齐了分析、干预、复习和系统设置能力：

- **学习分析**：新增 EDA 报告页面与 `/api/analytics` 接口，支持学习趋势、时段效率、目标完成预测、图表洞察和报告文本生成。
- **主动干预**：新增 `/api/interventions` 与前端干预页面，按学习时长、任务积压、到期复习自动判断风险等级，并生成每日提醒。
- **自主学习 Agent**：新增 `/api/agent/brief`、`/api/agent/prompt`、行动草案/执行/反馈接口与 `/agent` 页面，整合画像、记忆、目标、复习和错题，支持规则兜底、可选 LLM Planner、用户确认后创建任务，并将反馈写入记忆。
- **Anki 记忆卡**：新增 AnkiCard 数据模型、卡片管理接口、AI 生成、CSV 导入导出、SM-2 风格复习调度和离线同步。
- **计划与目标体验**：优化目标拆解、计划页面、今日聚焦动作、离线目标/任务同步和重规划流程。
- **笔记编辑**：新增 Toast UI Markdown 实时编辑器，支持图片上传、任务列表快捷输入、代码高亮和数学公式样式。
- **界面与设置**：重构主布局与页面外观，新增主题切换、自定义背景、系统版本检查、激励语录和统计弹窗。
- **后端稳定性**：完善数据库初始化、Alembic 环境、配置校验、上传目录处理、RAG 自动索引和多 AI 供应商路由。
- **安全与仓库卫生**：示例配置统一使用占位符，移除配置说明中的明文密钥，并忽略本地 `.aionrs/` 会话目录。

---

## 快速开始

> 项目当前处于 beta / active development 阶段，适合本地学习、二次开发和开源试用。欢迎通过 Issue 反馈真实使用中的 bug 和体验问题。

### 方式一：Windows 双击体验（最简单）

适合只想本地跑起来看看 UI、交互和基础功能的用户。

**你只需要提前安装：**

- Python 3.10+：https://www.python.org/downloads/
- Node.js 18+ LTS：https://nodejs.org/

然后：

```bash
git clone https://github.com/wlohf/Maieutor.git
cd Maieutor
```

在 Windows 文件管理器里双击：

```text
start.bat
```

或者双击中文入口：

```text
一键启动.bat
```

脚本会自动完成：

- 检查 Python / Node / npm
- 创建 `backend\venv`
- 自动生成本地开发用 `backend\.env` 和安全随机 `SECRET_KEY`
- 默认使用 SQLite 本地数据库
- 默认关闭 RAG 向量索引，方便先体验 UI 和基础功能
- 首次安装后端和前端依赖，后续启动会自动跳过已安装依赖
- 启动后端 `http://localhost:8000`
- 启动前端 `http://localhost:5173`
- 自动打开浏览器

停止服务：

```text
stop.bat
```

> 第一次运行需要下载 Python / npm 依赖，可能比较慢。以后再次双击会复用已安装依赖。

> 如果你只想先看页面和交互，可以暂时不填 AI Key；需要 AI 聊天、AI 生成、RAG 语义检索时，再到设置页或 `backend\.env` 里配置 DeepSeek / OpenAI 等 Key。

### 方式二：Docker Compose 一键体验

适合想用容器隔离完整前后端环境的用户。

**1. 克隆项目**

```bash
git clone https://github.com/wlohf/Maieutor.git
cd Maieutor
```

**2. 创建根目录 `.env`**

```bash
cp .env.example .env
```

编辑 `.env`，至少填这些值：

```env
DB_PASSWORD=replace_with_strong_database_password
SECRET_KEY=replace_with_random_secret_at_least_32_chars

# 可选：需要 AI 功能时再配置
DEFAULT_AI_PROVIDER=deepseek
DEEPSEEK_API_KEY=your_deepseek_api_key_here
DEEPSEEK_MODEL=deepseek-chat
DEEPSEEK_BASE_URL=https://api.deepseek.com/v1
```

生成 `SECRET_KEY`：

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

**3. 启动**

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
```

访问：

```text
http://localhost
```

停止：

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml down
```

### 方式三：手动本地开发启动

适合想改代码、调试、提交 PR 的开发者。本地开发默认使用 SQLite。

**1. 克隆项目**

```bash
git clone https://github.com/wlohf/Maieutor.git
cd Maieutor
```

**2. 配置后端环境变量**

```bash
cp backend/env.example backend/.env
```

编辑 `backend/.env`：

```env
DATABASE_URL=sqlite+aiosqlite:///./data/study.db
SECRET_KEY=replace_with_random_secret_at_least_32_chars

DEFAULT_AI_PROVIDER=deepseek
DEEPSEEK_API_KEY=your_deepseek_api_key_here
DEEPSEEK_MODEL=deepseek-chat
DEEPSEEK_BASE_URL=https://api.deepseek.com/v1

DEBUG=True
ENVIRONMENT=development
CORS_ORIGINS=["http://localhost:5173", "http://localhost:3000"]
MATERIAL_UPLOAD_MAX_MB=200
IMAGE_UPLOAD_MAX_MB=50
```

**3. 启动后端**

```bash
cd backend
pip install -r requirements.txt
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

API 文档地址：

```text
http://localhost:8000/docs
```

**4. 启动前端**（另开一个终端）

```bash
cd frontend
npm install
npm run dev -- --port 5173
```

访问：

```text
http://localhost:5173
```

> 本地开发模式默认只监听本机（`127.0.0.1`）。开发模式放宽了多项安全检查（如允许访问本机 AI 服务），不要用 `--host 0.0.0.0` 暴露给局域网或公网；需要多人访问时请使用 Docker Compose 部署。

> 不要把自己的 `.env`、数据库文件、上传目录或真实 API Key 提交到 GitHub。

### 首次使用建议流程

1. 注册一个本地账号并登录。
2. 如果要体验 AI 功能，打开设置里的 AI Provider，填写 DeepSeek 或其他模型 Key，并点击“测试连接”。
3. 如果要体验联网搜索，打开 AI 设置里的“联网搜索”，可填写 Tavily Key；不填 Key 时也可以测试 DuckDuckGo / Bing 兜底。
4. 上传一份小型 Markdown / TXT / PDF 学习资料。
5. 创建一个项目，把资料关联进去。
6. 在 AI 对话中询问资料内容，确认资料引用和回答正常。
7. 记录几条错题、写一条笔记、完成一次复习。
8. 使用番茄钟完成几次学习后，到用户画像页刷新画像。

### 常见问题

**Q: 启动时报 `SECRET_KEY 未安全配置`？**

A: 后端要求非调试环境必须配置至少 32 字符的 `SECRET_KEY`。按上面的命令生成并写入 `.env`。

**Q: AI 测试提示 API Key 未配置？**

A: 检查 `.env` 中的 `DEFAULT_AI_PROVIDER` 是否和你填写的 Key 对应。例如使用 DeepSeek 时应配置：

```env
DEFAULT_AI_PROVIDER=deepseek
DEEPSEEK_API_KEY=...
```

如果你是在页面里手动填写 Key，需要保存后再点击测试连接。

**Q: RAG / 向量检索不可用？**

A: RAG embedding 默认走 OpenAI 兼容 embedding 配置。仅配置 DeepSeek Chat Key 不一定能提供 embedding。现在系统会自动降级：资料创建、问答和分析不会因为 embedding 失败而中断；资料搜索会回退到关键词检索。若希望获得更好的语义搜索效果，请配置支持 `/v1/embeddings` 的 OpenAI 兼容服务。

**Q: 没有 Tavily Key 还能联网搜索吗？**

A: 可以。Tavily 是更高质量的可选搜索路径；没有 Tavily Key 时，应用层搜索会使用 DuckDuckGo / Bing 作为最终兜底。搜索质量会受搜索引擎页面结构和网络环境影响。

**Q: AI token 上限应该怎么设置？**

A: 输出 token 上限控制回答最长长度；上下文 token 上限控制发送给模型的聊天历史预算。一般可以先保持默认，需要长文回答时调高输出上限，长对话容易超上下文时再调高上下文上限。

**Q: 前端能打开但接口 401/500？**

A: 先确认已经登录；再查看后端日志：

```bash
docker compose logs -f backend
# 或本地开发时查看 uvicorn 终端输出
```

### Windows 一键启动

仓库中保留了 `start.bat`、`start.ps1`、`一键启动.bat` 等脚本，适合 Windows 用户快速尝试。不同系统环境差异较大，如果脚本失败，推荐优先使用 Docker Compose 或本地开发启动方式。

---

## 项目结构

```
Maieutor/
├── backend/
│   ├── app/
│   │   ├── ai/                # Multi-LLM Router + RAG 服务
│   │   │   ├── factory.py     # LLM 提供商工厂
│   │   │   ├── rag_service.py # LlamaIndex + ChromaDB
│   │   │   └── prompts.py     # 系统提示词
│   │   ├── models/            # SQLAlchemy 数据模型（18 张表）
│   │   ├── routers/           # FastAPI 路由（22 个模块）
│   │   ├── services/
│   │   │   ├── event_tracker.py   # 学习行为事件追踪
│   │   │   ├── profile_service.py # 用户画像计算
│   │   │   └── memory_service.py  # AI 记忆管理
│   │   └── main.py
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── pages/             # Dashboard / Anki / EDA / Intervention 等功能页面
│       ├── services/          # API 调用层
│       ├── sync/              # 离线同步引擎与适配器
│       └── stores/            # Zustand 状态
├── data/
│   ├── study.db               # SQLite 数据库
│   └── uploads/               # 上传的学习资料
├── docker-compose.yml
└── README.md
```

---

## License

本项目以 [GNU AGPL-3.0](LICENSE) 开源，Copyright (C) 2026 xyleisure and contributors。

你可以自由使用、修改和分发，包括商业用途；但如果你修改了代码并通过网络对外提供服务，必须以同样的许可证向用户提供修改后的对应源代码。

需要其他授权方式（例如闭源商用），请在 GitHub Issues 联系作者。

修改代码后对外提供服务时，请将 `SOURCE_CODE_URL` 指向你提供对应源代码的位置，以便用户访问。
