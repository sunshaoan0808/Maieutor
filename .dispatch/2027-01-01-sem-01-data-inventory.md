# SEM-01 学习数据语义现状盘点（只读调研）

## 目标
产出一份可直接用于设计“统一数据语义层”的事实清单，写入 `docs/plans/2027-01-01-data-semantics-inventory.md`。不改任何业务代码。

## 调研范围（必须逐一核对源码，给文件路径 + 行号/函数名）
1. 今日主行动 / 今日学习快照：`backend/app/services/day_progress.py`、`study_brief_prep_service.py`、`learning_focus_service.py`、`mcp_today_brief_service.py`、`coach_skills/minimum_next_step.py` 及 `/today` 相关 router。
2. 复习到期 / 逾期 / 统计：`review_due_count.py`、`review_stats.py`、`review_attempts.py`、`review_reminders.py`、`review_scheduler.py`、`review_schedule_identity.py`、`routers/review.py`。
3. 学习进度 / 完成本课：`rolling_study_service.py`、`chat_progress.py`、`reading_stats_service.py`、`learning.py` router 中 progress / complete / start 接口，以及相关模型字段。
4. 时区与日期边界：全仓搜索 `date.today()`、`datetime.now()`、`utcnow()`、`ZoneInfo`、`Asia/Shanghai`、`today_start`、`local_date` 在学习统计中的用法，列出不同口径。
5. 数据过滤条件：status/soft delete/unenrolled/active/wrong_question.chapter_id 等对统计的影响。

## 输出文档必须包含
- **指标字典表**：每个指标（今日主行动、今日到期、逾期、已完成本课、学习进度、复习统计）→ 现行公式/SQL 语义 → 生产者文件:行 → 消费接口 → 发现的差异或风险。
- **调用关系图**（文本/mermaid）：UI 接口 → service/helper → SQL/模型。
- **不一致清单**：按“真实影响（高/中/低）”排序，每条给证据文件行号，不要泛泛而谈。
- **统一层接口草案**（不写实现）：建议函数名、入参、返回字段，覆盖上述指标；标注哪些旧函数可以变成兼容转发。
- **现有测试映射**：已有测试文件与覆盖点，列出缺口。

## 文件白名单（只准新建/修改这些）
- `docs/plans/2027-01-01-data-semantics-inventory.md`

## 禁止
- 禁止任何 git 命令（add/commit/push/checkout/reset 都不行）
- 禁止改代码、测试、配置、数据库
- 禁止打印或写入 token/API key/连接串
- 禁止修改白名单外的文件
- 不要运行写库操作；只读检索即可

## 验收
- 文档中每个结论带源码路径和行号
- 检查 `git status --short` 仅白名单文件变动（只查看，不改 git 状态）
- 输出实际检索命令/searched symbols 摘要与文档字数

## 输出格式
- 文档路径
- 发现的前 5 个最重要不一致（一句话+证据路径）
- 任何不确定/未覆盖项（直说）
