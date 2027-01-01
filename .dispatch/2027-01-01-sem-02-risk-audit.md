# SEM-02 学习数据语义历史缺陷与测试缺口审计（只读调研）

## 目标
从历史缺陷记录和现有测试中找出“今日/复习/逾期/课程完成/学习进度”语义相关的高风险点，写入 `docs/plans/2027-01-01-data-semantics-risk-audit.md`。为统一语义层提供回归用例清单。不改任何代码。

## 调研范围
1. 读 `issues.md` 与 `docs/` 下问题记录，搜索关键词：逾期、到期、今日、复习、完成本课、进度、chapter_id、时区、跨日、重复、统计、streak、主行动。
2. 检索 `backend/tests/` 与 `frontend/src/**/*.test.*` 中与 today/review/overdue/progress/lesson complete/day_progress/rolling_study/reading_stats 相关测试，列文件与覆盖语义。
3. 阅读 `backend/app/services/day_progress.py`、`review_due_count.py`、`review_stats.py`、`rolling_study_service.py`、`reading_stats_service.py`、`chat_progress.py` 中的边界处理与 SQL 条件（可以引用 SEM-01 文档若已出现，但不要等它）。
4. 从 git 历史只读查找相关修复提交（可用 `git log --oneline --grep`，禁止任何改变 git 状态的命令）。

## 输出文档必须包含
- **历史缺陷回归表**：日期/提交 → 现象 → 根因 → 修复位置 → 是否需要纳入统一层回归测试。
- **关键边界用例清单**：东八区 23:59→00:00 跨日、UTC vs CST、due_at 等于 now 的边界、已过期多天、已完成/未完成、取消/退课/删除、`chapter_id` 为空、重复提交完成本课、时区缺失用户、历史脏数据。每条给“输入→期望输出”。
- **覆盖缺口矩阵**：指标 × 现有测试（有/无/仅mock），指出只测理想路径的测试。
- **建议新增测试文件名与最小断言**（不写测试实现，除非放文档伪代码）。
- **必须先确认的产品口径问题**：列成问题清单，不下结论。

## 文件白名单（只准新建/修改这些）
- `docs/plans/2027-01-01-data-semantics-risk-audit.md`

## 禁止
- 禁止任何 git 写命令（add/commit/push/checkout/reset/stash 都不行）；只读 `git log/show/grep` 可以
- 禁止改代码、测试、配置、数据库
- 禁止打印或写入 token/API key/连接串
- 禁止修改白名单外的文件

## 验收
- 每个历史缺陷带来源（issues.md 行号或 commit sha）
- `git status --short` 仅白名单文件变动（只查看）
- 输出扫描的关键词/文件数摘要与文档字数

## 输出格式
- 文档路径
- 最危险的 5 个回归缺口（带来源）
- 需要用户/主控确认的口径问题
- 不确定项（直说）
