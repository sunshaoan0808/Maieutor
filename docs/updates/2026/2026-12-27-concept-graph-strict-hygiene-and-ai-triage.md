# 知识星图严格约束与 AI 自动筛查（双层净化）方案

> 日期：2026-12-27
> 状态：已落地并部署上线（合入 `v2.5.3` 迭代批次）
> 关联台账：[`PROMO_AND_ISSUE_LOG.md`](./PROMO_AND_ISSUE_LOG.md)（`#28`）

---

## 1. 痛点与线上诊断

仅靠基础正则对不同学科、不同格式的资料抽词，即使拦截了数学试卷里的「单选题 / 故选 / 下列正确的是」，面对技术书、学习笔记、自测模板、README 或综合讲义时，仍然会涌入大量非知识点噪声（实查线上数据库发现活跃账号下存在数百条待确认噪声）：

- **Markdown 粗体/行内代码滥抽**：旧版 `_INLINE` 会把全文每一个 `**加粗词**` 和 `` `代码词` `` 无差别当作知识点，导致 `本次状态`、`环境与版本`、`练习方式`、`复习原则`、`记录缺口`、`每次只追问一项`、`questions.json`、`PDF` 等全部进星图；
- **完整问句与操作说明句**：例如 `为什么必须做混合检索`、`如何处理中英文语义等价`、`答案是否正确使用它`、`是否足以回答`、`一种常见的加权 RRF 写法为`、`检查顺序可以是`、`下面各模板均适用`；
- **带编号的多主题拼接标题 / 模板标题**：例如 `1. 模型类别与计算复杂度`、`6. RAG 指标的口径与 Faithfulness`、`模板 A：带着问题读原书`、`五维评分：每维 0～2 分，共 10 分`；
- **纯规则的天然天花板**：不同学科（数学、AI 工程、法律、医学、历史）术语形态差异极大，仅靠正则穷举永远无法准确完成语义层面的“这是不是值得学、值得考的核心知识点”判断。

---

## 2. 双层架构设计

### 2.1 第一层：零成本源头硬约束（`concept_graph_service.py`）

在资料上传/同步瞬间执行，不消耗任何模型 Token，第一时间把明显噪声挡在星图门外：

1. **收紧粗体抽取 `_INLINE`**：不再无差别抓取正文中任意 `**...**` 或 `` `...` ``，改为仅识别显式定义型加粗（`**术语**：...` / `**术语**是指...` / `**术语**定义为...`），消除 80%+ Markdown 文档的排版强调噪声；
2. **收紧候选长度与形态约束**：
   - 纯中文概念名上限收紧至 `18` 字（英文/中英混合术语保留 `36` 字符），单篇资料上限从 `40` 下调至 `24`；
   - 自动剥离标题前导序号（`1. ` / `2. `），但拒绝用 `、` + `与/和` 拼接的多主题目录长标题；
   - 拦截完整疑问句/判断句（含 `为什么` / `如何` / `怎么` / `是否` / `能否` / `哪些` / `什么`）；
   - 拦截学习流程/模板/文档元词（`本次状态`、`环境与版本`、`练习方式`、`复习原则`、`缺口清单`、`自测记录模板`、`分类目录`、`资料范围与来源`、`模板 A/B/C`、`五维评分`、`入门`、`评测`、`范围` 等）以及句尾谓语片段（`可以是`、`思路是`、`写法为`、`表达为`、`使用它`、`均适用`）；
   - 拦截文件名（`*.json`、`*.md`、`*.py` 等）与裸格式标签（`PDF`、`DOCX`、`CSV`、`JSON` 等）。

### 2.2 第二层：AI 自动语义判别与后台静默净化（`concept_ai_triage_service.py`）

新增专门的 AI 知识点裁判服务，采用**两段式筛查 + 零锁异步 + 完整可回溯审计**：

1. **Stage A（0 Token 规则快筛）**：对所有历史遗留与新增的 `pending` 候选先过一遍新版硬约束，凡明显属于非知识点的旧噪声立刻自动标为 `rejected`（审计记录 `actor="ai_triage_rule"`），完全不浪费模型额度；
2. **Stage B（AI 批量语义判别）**：
   - 将通过规则快筛的 `pending` 候选连同来源资料名与简短上下文摘录（~120 字）分批打包（每批最多 35 条，1 次结构化 JSON 调用），让模型以「学科知识图谱编辑」标准逐条判定：
     - `keep`（真正的学科/专业核心知识点，可独立学习、复述、出题检验）→ 当 `confidence >= 0.78` 时自动转为 `confirmed`，同步确认来源证据，并在原简述为空时自动补齐一句通俗定义；
     - `reject`（非知识点：题型/题干/目录模板/流程说明/完整问句/文件名/公式碎片/泛泛元词）→ 当 `confidence >= 0.70` 时自动转为 `rejected`；
     - `uncertain`（真正边界模糊项）→ 保持 `pending` 留给用户决定，并记录 `ai_triaged_uncertain` 审计标记避免后台死循环重复调用；
   - **安全与权限红线**：
     - 绝不修改用户已手动 `confirmed` 或 `rejected` 的节点；
     - 每条 AI 判定均写入 `ConceptAuditEvent`（含理由与置信度），随时可逆；
     - 严格采用「零数据库锁跨 LLM 调用」设计，兼容 PostgreSQL 与桌面端 SQLite，完整复用 `silent_ai_policy.py`（含本地 Ollama 超时/额度友好策略与租约崩溃恢复）。
3. **双入口触发**：
   - **上传后后台自动跑**：`material_service.py` 同步概念产生新 `pending` 候选后自动入队去重的 `AgentJob(agent="concept_triage", task="triage_pending_concepts")`，由 `CoachIdleDigestWorker` 在后台静默消费；
   - **星图页一键立即筛查**：新增 `POST /api/concepts/ai-triage`，前端在知识星图「批量整理」浮层顶部新增 **「AI 智能筛查」** 按钮，一键帮老用户清理历史积压的待确认节点（即使暂未配置 AI 模型，也会优雅降级执行 Stage A 规则快筛并清晰提示结果）。

---

## 3. 涉及文件

- 后端：
  - `backend/app/services/concept_graph_service.py`（收紧硬约束、定义型 `_INLINE`、降低单篇噪声上限）
  - `backend/app/services/concept_ai_triage_service.py`（新建：两段式规则快筛 + AI 批量判别 + 异步入队与 Worker 消费）
  - `backend/app/services/agent_job_recovery_service.py`（纳入 `concept_triage` 租约回收）
  - `backend/app/services/material_service.py`（上传/更新产生待确认候选后自动入队 AI 筛查）
  - `backend/app/services/coach_idle_digest_worker.py`（注册 `run_due_concept_triages` 后台消费）
  - `backend/app/routers/concepts.py`（新增 `POST /api/concepts/ai-triage`）
  - `backend/tests/test_concept_ai_triage.py`（新建：严格约束 + 规则快筛 + AI 判别 + 后台任务队列回归测试）
- 前端：
  - `frontend/src/services/graphApi.ts`（新增 `aiTriageConcepts`）
  - `frontend/src/features/graph/GraphPage.tsx` & `graph.module.css`（在「批量整理」浮层顶部增加一键「AI 智能筛查」按钮与结果反馈）
