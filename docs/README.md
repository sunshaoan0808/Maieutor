# 文档导航

> 更新日期：2026-12-27

> 2026-10-11 起项目更名为**启问 Maieutor**；此前历史文档中的 Mnemox 指同一项目。

本目录只保留当前实现基线、仍有效的架构决策、可复用的验证证据和周期更新。需要判断“现在是什么”和“下一步做什么”时，优先阅读现行基线，不要把历史方案当成待办清单。

## 2026-12-27 三层渐进式题目蒸馏与学习行为教练

- [当前路线图](roadmap.md)确定排期顺序。[设计与验收单](updates/2026/2026-12-27-question-distillation-and-learning-coach.md)记录三层渐进式蒸馏策略、代码入口、任务依赖和回退底线。**第零阶段（Step 0）已完成本地实现与验收**，P0–P2 待按精简方案推进。
- 按阶段直达 [核心原则与三层策略](updates/2026/2026-12-27-question-distillation-and-learning-coach.md#核心原则与三层策略)、[第零阶段已完成项（Step 0）](updates/2026/2026-12-27-question-distillation-and-learning-coach.md#第零阶段已完成项step-0)、[P0 精简专项训练](updates/2026/2026-12-27-question-distillation-and-learning-coach.md#p0)、[P1 考法地图与行为教练](updates/2026/2026-12-27-question-distillation-and-learning-coach.md#p1)、[P2 自主性与按需增强](updates/2026/2026-12-27-question-distillation-and-learning-coach.md#p2)。
- 研发离线对照见[研发前置验证与验收](updates/2026/2026-12-27-question-distillation-and-learning-coach.md#研发前置验证与验收)，仅供选型验证，不提供用户入口。

## 竞品研究与产品验证

- **启问与 DeepTutor 竞品研究**（2026-12-23，内部评测记录）分析源码、公开使用反馈和隔离实验，提供首课设计、七日独立迁移的对照方案与复验清单。正式排期见[路线图](roadmap.md)。
- **从笔记疑点到独立判断的教练优化方案**（2026-12-24，内部评测记录）保留笔记反例、续学与独立验证的早期提案和复现实验。后续排期以路线图为准。

## 现行基线

| 文档 | 用途 |
| --- | --- |
| [第二轮推广核心功能与体验升级汇总](updates/2026/2026-12-20-promotion-14day-summary.md) | 2026-12-06 至 12-20 全量升级事实源：全链路静默蒸馏（学习 DNA、整书/单篇/文件夹骨架、`SKILL.md` 导出、A/B 6.4→9.3）、Intelligent UI 卡片、渐进式披露、官网与 README 同步清单 |
| 个性化教学决策：开发与验收规格 | 12 月 18 日设计基线及本地实现与验收记录。覆盖课堂意图、教学编排、个性化案例与路线、教法反馈和纠偏 |
| [第二轮推广前复核与修复方案](evaluation/2026-12-17-second-promotion-audit.md) | 12 月 17 日官网与工作区对照、数据丢失复现、注册和模型重试、安装渠道、推广前验收 |
| 第二阶段收尾开发与验收单 | 现有问题、复现步骤、逐项验收、上线与第二轮推广；动态黑板留到第三阶段 |
| [启问的核心竞争力与设计理由](product-advantages.md) | 从自学者的四个角色理解产品优势、学习方法和用户痛点；含后台备课、诊断式出题、能力边界与验证案例，供产品、宣传与 AI 阅读 |
| [需求基线](requirements.md) | 产品定位、北极星指标、范围、非目标和验收边界 |
| [路线图](roadmap.md) | 阶段顺序、完成标准、当前检查点和冻结清单的唯一权威来源 |
| [技术基线](technical.md) | 当前代码实现、数据边界、运行约定和技术债 |
| [README 历史技术概览](readme-technical-archive.md) | 旧 README 的架构、技术栈、项目结构和版本说明；历史资料，不代表当前实现 |
| [进度文档](progress.md) | 当前发布版本、主线状态、验证证据和已知限制 |
| [正式发布验收](release-acceptance.md) | 候选门禁、Windows 签名与安装、生产升级、发布和停止条件 |
| [API Contract](api/README.md) | OpenAPI 事实源、前端 Service 边界、领域 API 导航与错误契约 |
| [数据库升级演练报告](database-rehearsal-2026-08-05.md) | SQLite/PostgreSQL 计数、SHA256、恢复验证和回滚预案 |

根目录的 [README](../README.md) 是项目总览，[PRODUCT.md](../PRODUCT.md) 是产品说明；Windows 本地启动请看 [启动指南](../启动指南.md)。

## 2026-12-14 教练备课与理解判断

- **[本次网页端更新与体验方法](updates/2026/2026-12-14-coach-lessons-release.md)** · [真实模型与浏览器验收](evaluation/2026-12-14-lesson-live-acceptance.md)。
- [静默备课首版范围、实施顺序与验收](superpowers/specs/2026-12-14-lesson-prep-v1.md)：第七轮收口方案，含空闲生成额度与纠正后立即续学的两组实测及回归记录。
- [资料路线与静默备课](superpowers/specs/2026-12-14-material-teaching-mainline.md) · [上下文与差异传递实验](evaluation/2026-12-14-lesson-prep-context.md)：首版行为、选材与上下文限制。
- 设计研讨：[诊断式备问](superpowers/specs/2026-12-14-diagnostic-question-design.md) · [从独立表现倒推备课](superpowers/specs/2026-12-14-lesson-prep-quality.md) · [这次答对，究竟证明了什么？](superpowers/specs/2026-12-14-lesson-prep-evidence.md)。
- [如何发现误解，又能及时放下误判](superpowers/specs/2026-12-14-lesson-prep-misconceptions.md)：第四轮整体设计方向已采纳，含引语、算错、同章不同命题与撤回后再备课的隔离对照。
- [此刻怎么教，哪一步留给学生？](superpowers/specs/2026-12-14-teaching-method-selection.md)：第五轮整体设计方向已获认可，含教法选择、四组离线对照与后测依据。
- [一门课怎样连起来，又允许学生随时改道？](superpowers/specs/2026-12-14-course-pacing.md)：第六轮整体设计方向已获认可，含跨章教学节奏、路线与练习衔接实测、静默实现和减负边界。

## 2026-12-13 跨模型功能一致性检查

- [换模型后，学习功能能否照常使用？](evaluation/2026-12-13-cross-model-functionality.md)：基线反例、五阶段设计、[本地实现与验收](evaluation/2026-12-13-cross-model-functionality.md#本地实现与验收)及真模型对照入口。

## 2026-12-13 学习反馈与举一反三

- [网页端更新说明与体验路径](updates/2026/2026-12-13-learning-feedback-release.md)：从教材原题、随堂讲评和「今天」接续体验本轮改动，附提交范围与发布核对项。
- [让一次作答改变后面的教学](superpowers/specs/2026-12-13-learning-by-recall.md)：以真实尝试、反馈、迁移和延迟回忆验收，时间只作体验参照。
- [优化前的入口实测](updates/2026/2026-12-13-five-minute-learning-audit.md)：新用户答题、反馈、关页续学的浏览器基线和原始反例。

## 2026-12-12 学习成长闭环 1.2（G1–G7，当前实施定稿）

- [从接着学到独立解决问题](superpowers/specs/2026-12-12-learning-growth-design.md)：七条原则、四个内部里程碑、发布边界、L1.5 深度理解、复习与教学修复分流、双轨计时及开放探索。
- [实施与验收手册](superpowers/plans/2026-12-12-learning-growth-runbook.md)：五段式架构、F1–F9 复现样本、C01–C35、D01–D21、X01–X06 三层验收、冷启动与长期指标。按[路线图](roadmap.md)从 G1/C01 开始。

## 2026-12-12 无感学习与自主教学（M01–M09，本地实现，未发布）

- [产品设计](superpowers/specs/2026-12-12-coach-led-learning-design.md)：从一条跨日学习体验说明教练如何使用证据、哪些操作静默执行、哪些选择留给用户。
- [实施与验收手册](superpowers/plans/2026-12-12-coach-led-learning-runbook.md)：基线反例、工作包 M01–M09、验收 A01–A17。阶段状态以[路线图](roadmap.md)为准。

## 2026-11-17 已确认方向专题（V2.1 设计候选，未实现）

以下为历史归档索引，原稿不随公开仓库分发。当前实现以[路线图](roadmap.md)和[验收记录](updates/2026/2026-12-12-growth-12-live-model.md)为准。

- 启问长期学习中间层 PRD V2.1：真实学习证据、外部授权、连接器、教学策略、教练及前端需求。
- 启问长期学习中间层技术设计 V2.1：数据、权限、回退、同步协议及迁移验收。
- V2 首次独立技术评审：5 个阻塞项、8 个改进项和 16 条验收用例，后续 V2.1 据此修订。
- V2.1 修订与静态检查记录：5 项 B0 的设计关闭映射、18 个需求追踪和 16 条验收用例。
- TASK-01 接口与迁移专项评审：OAuthGrant/SyncReceipt 复用边界、迁移头 v74、两表最小化与复合用户归属 FK。
- V2.1 分模块实施总手册（M01～M08）及编码助手分阶段提示词：工作包、任务顺序与 TASK-01A 提示词。

## 当前计划与对标基线

| 文档 | 定位 |
| --- | --- |
| [竞品对标基线（2026-12-11 刷新）](plans/2026-12-11-competitor-baseline.md) | **唯一对标基线**：Socratopia APK 实测 + Torto + zotero-AI-Butler；给出 `CB-P0/P1/P2` 差距条目、验收口径与冻结清单 |
| [课程优先 IA 蓝图](plans/2026-12-11-course-first-ia-blueprint.md) | 主线产品重构（P-1）：三层 IA 与六屏 |
| [借鉴 zotero-AI-Butler 的四条落地计划](plans/2026-12-10-ai-butler-borrowables.md) | 解析队列化、逐章精读、知识海报、AI 写权限分级 |
| [M1](plans/2026-12-11-m1-execution-brief.md) / [M2](plans/2026-12-11-m2-execution-brief.md) 执行简报 | 当前里程碑任务书 |

## 当前架构决策

| 日期 | 文档 | 状态 |
| --- | --- | --- |
| 2026-12-14 | [Gemini 网页伴学：教练规则、项目资料与随堂反馈](superpowers/specs/2026-12-10-web-companion-plugin-and-mcp-architecture.md) | **设计提案，未排期**：EXE + 插件免公网、免 MCP；含项目检索、逐题反馈与跨日续学的设计、后端隔离验证和普通网页对照。附[苏格拉底追问与费曼伴学技能试用稿](../integrations/gemini/maieutor-coach/SKILL.md) |
| 2026-09-29 | [ChatGPT MCP 学习桥接：需求与技术方案](superpowers/specs/2026-09-29-chatgpt-mcp-learning-bridge.md) | **服务端已实现，待真机验证**：以 ChatGPT 普通聊天作为可选学习入口，复用 Mnemox Context / Memory / Learner State；外部聊天原生落到 ChatConversation / ChatMessage，采用“接触时补齐”（ChatGPT 只在 @Mnemox 的消息里调用，无法逐轮自动同步；每次 @ 时补齐之前的聊天）、宽容对齐与幂等去重；记忆来源二选一：默认由 Mnemox 内部配置的 AI 提炼（`internal`，有界、不设每日上限），可选由 ChatGPT 附带结构化 checkpoint（`mcp`，Mnemox 侧不调用模型）；M1 后端与自动化测试已完成，真实 ChatGPT 是否遵从 checkpoint 待验证；M2 OAuth 与用户隔离已完成（含确认页与“已连接应用”页面，2026-10-06 本地提交、未推送），临时 PoC 的 Web 入口已开启 OAuth，待真机连接测试 |
| 2026-09-28 | [动态用户理解与连续辅导](superpowers/specs/2026-09-28-dynamic-user-understanding.md) | **已确认的后续产品方向，待实现**：AI 开放提出候选规律，依据独立证据、情境、反例和时间变化评估；Graphiti 承担连续记忆，Neo4j 支持补弱路径，SQL 保持规范来源；优先轻量统计，不预先堆叠模型 |
| 2026-09-04 | [Mnemox V2 图架构演进、技术选型与作品集目标决策](superpowers/specs/2026-09-04-mnemox-v2-graph-evolution-and-portfolio-architecture.md) | 当前工程基础：保留 Stage 6 默认 Runtime 双 NO-GO，建设 Optional Neo4j 与 Graphiti Temporal/Episodic Slice；后续产品目标由 2026-09-28 决策扩展 |
| 2026-09-04 | [Mnemox V2 图基础设施提前建设策略](superpowers/specs/2026-09-04-mnemox-v2-graph-foundation-strategy.md) | 当前有效的基础原则：SQL Canonical、GraphStore 解耦、Projection/Outbox/Shadow/Rebuild 提前准备；已被同日增量 ADR 扩展为“默认 Runtime 不变 + 可选图后端主动建设” |
| 2026-09-04 | [Mnemox V2 Stage 6 最终 Go / No-Go](superpowers/specs/2026-09-04-mnemox-v2-stage6-final-go-no-go.md) | 历史评测结论仍有效：Neo4j / Graphiti 不作为默认产品 Runtime；该结论不再等于“停止实现”，后续按同日增量 ADR建设可选能力 |
| 2026-09-03 | [Mnemox V2 Stage 6 Neo4j Shadow Hold](superpowers/specs/2026-09-03-mnemox-v2-stage6-neo4j-shadow-hold.md) | 已被 2026-09-04 最终 ADR 取代；保留作为中间 Hold 证据 |
| 2026-09-02 | [Mnemox V2 Claim 中心知识图谱实施设计](superpowers/specs/2026-09-02-mnemox-v2-claim-centered-knowledge-graph-implementation.md) | Stage 0～6 工程/Spike 已执行；Stage 6 双 NO-GO，Stage 4/5 的真人与真实匿名质量验收继续单列后置 |
| 2026-08-23 | [SQL 时态记忆生命周期决策](superpowers/specs/2026-08-23-temporal-memory-lifecycle-adr.md) | 当前有效：事实身份、当前事实唯一性、冲突审核、用户纠错、自动失效与派生清理；Graphiti 后续范围由 09-04、09-28 决策扩展 |
| 2026-08-22 | [概念图谱与学习推荐决策](superpowers/specs/2026-08-22-concept-graph-learning-recommendations-adr.md) | 当前有效：SQL 概念审核、关系来源、人工治理、先修缺口与可解释学习推荐 |
| 2026-08-22 | [检索生命周期与质量决策](superpowers/specs/2026-08-22-retrieval-lifecycle-quality-adr.md) | 当前有效：资料 SQL/Chroma 投影契约、更新/删除/重建、离线质量门禁与真实 Qdrant Local no-go |
| 2026-08-13 | [笔记、上下文与记忆边界决策](superpowers/specs/2026-08-13-note-context-memory-architecture.md) | 当前有效：笔记三层逻辑存储、三阶段检索、记忆候选和学习证据边界；聊天笔记首条 ContextStore 业务流已完成接口收敛，完整生命周期仍待补 |
| 2026-08-03 | [学习智能底座架构决策](superpowers/specs/2026-08-03-learning-intelligence-foundation-architecture.md) | 当前有效：混合 RAG、概念图谱、时态记忆、学习者模型、投影和受控 Spike |
| 2026-07-26 | [知识层 / 检索底座 / Agent 架构决策](superpowers/specs/2026-07-26-knowledge-layer-context-substrate-agent-architecture.md) | 部分仍有效；关系型核心、FSRS、草案确认、用户隔离和 OpenViking 否决证据继续适用 |
| 2026-07-26 | [OpenViking Spike 结论](superpowers/specs/2026-07-26-openviking-spike-result.md) | 保留的否决证据：不满足 Windows 桌面分发门槛 |

08-03 决策覆盖 07-26 决策中关于 `Concept.mastery`、候选检索选型、Agent 框架排除和记忆边界的部分。新的选型或架构变化必须新增带日期的决策文档，并写清验收、删除、迁移和回滚证据。

## 当前实施计划

- [动态用户理解与连续辅导实施计划](superpowers/plans/2026-09-28-dynamic-user-understanding-plan.md)：数据与评测契约 → 开放假设与动态评估 → Graphiti 连续记忆 → 建议结果闭环与知识补弱 → 长期验证；阶段状态统一维护在路线图。
- [Neo4j / Graphiti 上线前 2～4 周实施计划](superpowers/plans/2026-09-04-mnemox-v2-neo4j-graphiti-implementation-plan.md)：按“领域模型 → GraphStore → Optional Neo4j Backend → Knowledge Path → Explainable Multi-hop → 真实 Benchmark → Graphiti Temporal Slice → 上线/面试材料”执行。

## 启动与开发

- [启动指南](../启动指南.md)：Windows 一键启动、手动启动、依赖准备和数据库迁移。
- [后端 README](../backend/README.md)：FastAPI、环境变量、迁移入口和后端测试。
- [前端开发与测试](../README.md#场景三本地二次开发调试sqlite-免-docker)：React/Vite、页面、同步和前端测试。
- [功能更新维护说明](updates/README.md)：周期记录的格式、目录规则和验证要求。

## 持续记录

- [更新记录模板](updates/_template.md)
- [2026-09-28 SQLite 与 PostgreSQL 统一迁移与方言收拢](updates/2026/2026-09-28_sqlite-postgres-unified-schema.md)
- [2026-09-28 向量重置、关键词检索与数据归属修复](updates/2026/2026-09-28_retrieval-reset-keyword-owner-hardening.md)
- [2026-09-28 聊天流、资料上传与检索投影稳定性修复](updates/2026/2026-09-28_chat-upload-retrieval-hardening.md)
- [2026-09-28 动态理解首批证据基础](updates/2026/2026-09-28_behavior-evidence-foundation.md)
- [2026-09-28 动态用户理解方向与实施计划](updates/2026/2026-09-28_dynamic-user-understanding-direction.md)
- [2026-09-28 图 SDK 依赖与集成核验](updates/2026/2026-09-28_graph-sdk-dependencies.md)
- [2026-09-04 Mnemox V2 图架构演进与 Stage 7 重新打开](updates/2026/2026-09-04_mnemox-v2-graph-evolution-plan.md)
- [2026-09-04 Mnemox V2 Stage 6 最终收口与双 NO-GO](updates/2026/2026-09-04_mnemox-v2-stage6-final.md)
- [2026-09-03 文档来源唯一性治理](updates/2026/2026-09-03_documentation-source-of-truth.md)
- [2026-09-03 Mnemox V2 Stage 6 Neo4j / Graphiti Shadow 第一纵向切片](updates/2026/2026-09-03_mnemox-v2-stage6-shadow.md)
- [2026-09-03 Mnemox V2 Stage 5 Sparse Knowledge 第一纵向切片](updates/2026/2026-09-03_mnemox-v2-stage5-sparse.md)
- [2026-09-03 Mnemox V2 Stage 4 Association V2 + SqlGraphStore 受控纵向切片](updates/2026/2026-09-03_mnemox-v2-stage4.md)
- [2026-09-03 Mnemox V2 Stage 3 Entity Resolution 与 Knowledge Embedding](updates/2026/2026-09-03_mnemox-v2-stage3.md)
- [2026-09-03 Mnemox V2 Stage 2 统一抽取、Grounding 与可恢复 Run](updates/2026/2026-09-03_mnemox-v2-stage2.md)
- [2026-09-02 历史诊断数据可回滚清理](updates/2026/2026-09-02_historical-diagnostic-cleanup.md)
- [2026-09-02 检索长操作并发 Fencing](updates/2026/2026-09-02_retrieval-operation-fencing.md)
- [2026-09-02 检索投影原子身份创建](updates/2026/2026-09-02_retrieval-projection-atomic-identity.md)
- [2026-09-02 Mnemox V2 Stage 0 契约、评测与关闭开关](updates/2026/2026-09-02_mnemox-v2-stage0.md)
- [2026-09-02 Mnemox V2 Stage 1 Canonical Claim Schema](updates/2026/2026-09-02_mnemox-v2-stage1.md)
- [2026-09-02 Pydantic 显式字段兼容边界](updates/2026/2026-09-02_pydantic-field-compat.md)
- [2026-09-02 结构化安全诊断](updates/2026/2026-09-02_structured-safe-diagnostics.md)
- [2026-09-02 服务事务所有权架构守卫](updates/2026/2026-09-02_transaction-ownership-guard.md)
- [2026-09-02 用户画像原子 Upsert](updates/2026/2026-09-02_profile-atomic-upsert.md)
- [2026-09-01 安全错误摘要与诊断边界](updates/2026/2026-09-01_safe-error-boundary.md)
- [2026-09-01 UTC 时间契约与核心链路迁移](updates/2026/2026-09-01_utc-time-contract.md)
- [2026-09-01 用户画像投影事务边界](updates/2026/2026-09-01_profile-transaction-boundary.md)
- [2026-09-01 知识巩固周报来源追溯与只读草案](updates/2026/2026-09-01_weekly-knowledge-consolidation.md)
- [2026-09-01 Coach 干预效果 A/A 观察与成熟归因](updates/2026/2026-09-01_coach-intervention-aa-observation.md)
- [2026-09-01 AgentRuntime 时区、免打扰与多实例调度加固](updates/2026/2026-09-01_agent-runtime-scheduler-hardening.md)
- [2026-09-01 AgentKernel 规则 Planner 降级闭环](updates/2026/2026-09-01_kernel-rules-fallback.md)
- [2026-09-01 AgentKernel 供应商用量与配置单价对账](updates/2026/2026-09-01_agent-kernel-usage-reconciliation.md)
- [2026-08-23 SQL 时态记忆冲突、审核、纠错与自动失效](updates/2026/2026-08-23_temporal-memory-lifecycle.md)
- [2026-08-22 概念图谱与可解释学习推荐闭环](updates/2026/2026-08-22_concept-graph-learning-recommendations.md)
- [2026-08-22 统一检索生命周期、质量评测与 Qdrant 选型](updates/2026/2026-08-22_retrieval-lifecycle-quality.md)
- [2026-08-19 分支整合、冲突消解与文档基线校准](updates/2026/2026-08-19_to_2026-08-19.md)
- [2026-08-13 至 2026-08-17 ContextStore、Coach、Vault 与记忆声明收口](updates/2026/2026-08-13_to_2026-08-17.md)
- [2026-08-13 Phase 1 主线整合与分支收口](updates/2026/2026-08-13_to_2026-08-13.md)
- [2026-08-12 Outbox 运维闭环加固](updates/2026/2026-08-12_to_2026-08-12.md)
- [2026-08-09 Phase 1 工作区整合与验证](updates/2026/2026-08-09_to_2026-08-09.md)
- [2026-08-06 PostgreSQL 常驻 Outbox worker](updates/2026/2026-08-06_to_2026-08-06.md)
- [2026-08-04 至 2026-08-05 学习者模型、事件投影与文档收口](updates/2026/2026-08-04_to_2026-08-05.md)
- [2026-06-01 至 2026-06-07 更新记录](updates/2026/2026-06-01_to_2026-06-07.md)

周期记录用于说明已发生的变更和验证结果，不替代需求、路线图或技术基线。

## 版本与安全

- 当前发布说明：[v1.3.0](../release-notes-v1.3.0.md)。更早版本的发布说明已从工作区清理，历史仍可通过 Git 追溯。
- 不要在文档、脚本或示例中写入真实 API Key。真实密钥只放在本地 `.env` 或设置页的安全存储中。
- 数据库、上传目录、备份和运行产物不属于文档提交内容。

## 清理原则

2026-08-04 至 2026-08-05 已删除被现行基线替代的早期系统设计、Coach/RAG 方案、一次性实施计划、旧 UI 记录、旧修复记录和旧版本发布说明。后续若历史背景仍有证据价值，应合并成短说明或独立 ADR；不要继续创建与当前路线图并行的“第二份真相”。
