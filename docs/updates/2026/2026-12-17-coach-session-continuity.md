# 启问｜课堂主线与课后整理：实施与发布记录

对应[设计与验收基线](../../superpowers/specs/2026-12-17-coach-session-state-and-intent.md)。2026-12-17 07:23 UTC 已在 [maieutor.com](https://maieutor.com) 切换前后端镜像。

## 生产核验

- 专项提交：`5a7c361` 数据模型、`2026689` 教练和结算、`2ff9811` 草案反馈、`582ab3b` 回放与说明。发布分支 `production/coach-20261217` 的 `f27f364` 在此基础上保留切换前已在线的界面、流式和记忆改动；该快照按运行容器文件与前端私有清单核对，不以旧镜像标注的 `514a29c` 猜测线上内容。
- 切换前数据库已在 `20261217_106`。新备份经 SHA-256 校验、临时库恢复、迁移入口和 Alembic 差异检查，稳定表计数保持一致。切换仅替换前后端容器，保留数据库容器、持久卷和上一组镜像。
- `scripts/verify_deployment.py` 核对 619 份后端文件、805 份前端源文件和 652 份静态资源，无缺失、多余或摘要不符。公网首页、教练脚本与健康检查正常，未登录调用聊天与账户入口均返回 401。
- 线上只读核查原故障窗口：在续学问题之前可取回 14 轮完整问答，已读资料可定位到上下文工程。用相同字段结构在生产镜像内组装提示，主线入选、校验通过、未降级。没有把用户对话发送到外部模型。

## 一堂课如何接续

- **装配请求**：历史原文与课后提炼进度解耦。两种聊天接口使用同一个[历史窗口](../../../backend/app/services/coach_chat_store.py)，预算足够时保留原文；预算紧张时，只有最终完整入选、校验通过的压缩摘要才能替代较早原文。若摘要被丢弃或截断，按原快照恢复最近完整问答。独立复测不带入这些材料。
- **教练判断方向**：普通对话的 `parse_turn_constraints` 提取暂停、时间和答题约束，不给未匹配的话指定新课题。主教练结合历史、用户纠正和本窗状态决定继续、借用类比、深入或换课。工具路由选能力；不再截断主对话直接回复固定支线话术。无状态卡的旧窗口可用本人实际读过的资料标题作线索，搜索命中不能替代读过的资料。正式章节仍按学员明确选择绑定。
- **课中记事**：[状态服务](../../../backend/app/services/coach_session_state.py)按窗口维护主线、支线返回点、疑惑、教材原理、作答引用和纠正。普通流式对话可用 `read_session_state`、`update_session_state`；正文已完整且仅剩静默记事时结束工具循环，不再追加空白推理。同步接口、无工具模型靠短视图和原文接续。课中不会再按四轮或 8,000 Token 提炼，不再因老师说「其实」而另开错题判断调用。
- **课后处理**：[统一整理](../../../backend/app/services/coach_post_lesson.py)由手动小结、明确收课、章节换窗或空闲触发。每一批将模型提案和来源指纹持久化，应用前重查消息、状态版本和来源。常规短课合并记忆、复习与交接候选；长课按预算分窗，后窗须复核前窗候选。模型输出缺项和存储失败分别处理，存储失败复用有效提案。已有每日交接精修、静默备课等各有独立调度，不能把「一次整理」理解成整个系统每堂课只调用一次模型。
- **成果去向**：教材核心关系可独立成卡；单纯提问不能当作答错。无正式章节且证据成立的错题生成原会话待确认草案，通过现有通知和草案入口核对。真错后的进步保留历史；误判可追溯撤回。新窗口先取得已有停点，旧窗口的整理在后台执行。

## 数据库与开关

发布前按项目标准迁移到唯一 Alembic head `20261217_106`。`104` 加入状态卡与工具批次，`105` 加入课后整理提案、回执与桌面定时队列，`106` 加入 `conversation_summaries.compaction_summary`。历史 `summary` 保留给提炼和外部同步；旧库没有可信压缩正文时按需从原文重建。SQLite 与 PostgreSQL 均经隔离迁移验证。

`COACH_POST_LESSON_ENABLED=true` 为默认；关闭后切回旧提炼入口，保留历史窗口修复和已写入记录。`COACH_IDLE_DIGEST_ENABLED` 控制空闲工作器，`COACH_IDLE_DIGEST_MINUTES` 默认 30，`COACH_IDLE_DIGEST_POLL_SECONDS` 默认 60。服务端按空闲筛选，桌面端只处理已排队窗口和重试，不启动全库原文扫描。关闭自动整理时仍可手动结算。

## 验证与后续观察

本地收口：核心后端集成组（含 SQLite 和隔离 PostgreSQL）187 项通过；前端结算和草案入口 9 项通过；前端生产构建、Compose 配置和单一迁移头检查通过。这里按独立测试组记数，不叠加多轮重复执行。

- [第二章回放](../../../backend/tests/test_coach_session_continuity.py)：普通窗口连续 20 轮后引入 CPU 和商品缓存类比，检查同步和流式实际发送的消息、静默工具、意图约束及强制降级。模型返回为可控回放，验证的是请求与记录链路，不是对模型语义质量打分。
- [状态与工具](../../../backend/tests/test_coach_session_state.py)：检查正文后记事、混合工具、重放、中断、版本冲突、正式作答、证据撤回、越权和空闲计时。
- [课后整理](../../../backend/tests/test_coach_post_lesson.py)与[证据反例](../../../backend/tests/test_settlement_memory_evidence.py)：覆盖中途回来、状态更新、存储重试不重调模型、错误归因、提案缺字段、无章错题与换窗边界。[双库验证](../../../backend/tests/test_coach_lesson_migration.py)从迁移开始，完成课中记事及一次课后整理。
- 上线后用 `chat_turns.context_diagnostics.prompt_assembly` 观察 `degraded_to_safe_fallback`、`isolated_fragments`、`session_state_revision`、`session_state_included` 和 `runtime_tools`，用 `history_window` 核查 `retained_turns`、`digest_status`、`covers_until_message_id`、`uncovered_messages` 和 `fallback_reason`。降级后工具应为空，历史不足要能解释原因。
- 仍需使用实际主力模型在隔离账号观察类比后回归、真正换课、课中记事时机、漏记率、首字延迟与费用；超长历史的读取开销也需实测。验证时使用合成或脱敏材料，避免直接重放私人记录。

### 教学回放入口

[评估脚本](../../../backend/scripts/evaluate_cross_model.py) 的 `--continuity` 模式只运行四个合成分支：KV Cache 与 CPU 类比、被商品缓存带偏后续学、没有状态卡的旧窗口纠偏、明确转学数据库。默认离线只检查样本。`--live` 使用单独提供的 `EVAL_BASE_URL`、`EVAL_MODEL`、`EVAL_API_KEY`，配合 `--max-requests` 限定请求总数，服务使用一次性 SQLite。在不写报告时可选 `--show-replies` 供人工阅读。报告里的主题词、状态版本和换课标志只辅助定位；出现“KV Cache”一词不代表已经教对，应同时看教练最终推荐的知识点及理由。

[评估器离线回归](../../../backend/tests/test_evaluate_cross_model.py) 16 项通过，其中合成课堂分支通过真实路由、SDK 和模拟上游检验了请求与状态变化。实模回放在本地配置校验处停止，没有发送模型请求；实模的回答质量、调用数和延迟仍待补测。
