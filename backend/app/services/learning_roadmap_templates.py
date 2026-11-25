"""Curated *skill* roadmap templates, not assessments or persisted user plans.

The shell is identical across learning directions. The templates only supply
candidate topics and **advisory** ordering; they are not confirmed ConceptEdges.
Document basis: docs/learning/2026-11-14_personalized-learning-roadmap-design-v1.md
"""
from __future__ import annotations

from typing import Any


def node(key: str, title: str, *, aliases: tuple[str, ...] = (),
         why: str, criterion: str, action: str = "diagnose",
         prereqs: tuple[str, ...] = (), required: bool = True) -> dict[str, Any]:
    return {
        "key": key, "title": title, "aliases": aliases,
        "why": why, "assessment_criteria": criterion,
        "suggested_prerequisites": prereqs, "required": required,
        "default_action": action,
    }


AI_STAGES = [
    {
        "key": "diagnostic", "title": "全领域能力摸底",
        "objective": "先覆盖简历与岗位主要领域，不因一道错误无限追问",
        "exit_criteria": "完成主要技术方向的独立短答，未知项明确标为待评估",
        "nodes": [
            node("diagnostic-architecture", "项目架构与 AI Coding 复盘",
                 aliases=("AI Coding", "项目架构"), why="区分 AI 写出的功能与自己能解释、测试、修复的部分",
                 criterion="独立描述一条真实数据流、一个异常路径及最小测试"),
            node("diagnostic-documents", "文档证据与多存储摸底",
                 aliases=("DocumentIR", "TableIR", "文档解析"), why="验证企业标书与 RAG 项目中最重要的原文可信度",
                 criterion="解释跨页表格/原文定位，并举出一次证据错配处理"),
            node("diagnostic-routing", "模型路由与部署摸底",
                 aliases=("模型路由", "Docker", "Linux"), why="覆盖简历中容易被追问的服务运维与路由选择",
                 criterion="口述一次超时、路由失败或部署故障的排查步骤"),
        ],
    },
    {
        "key": "foundations", "title": "工程基础补强",
        "objective": "以实际接口和测试掌握 Python、SQL 与 LLM API 的关键边界",
        "exit_criteria": "独立修复一个 API 并写测试，解释一次幂等写入",
        "nodes": [
            node("python-fastapi", "Python async / FastAPI",
                 aliases=("Python async", "FastAPI", "asyncio", "Depends"),
                 why="Agent、RAG 服务的阻塞与异常处理建立在此基础上",
                 criterion="区分 await/I-O/阻塞，独立修复一个 FastAPI 路由并补失败测试", action="learn"),
            node("sql-transaction", "PostgreSQL 事务 / 幂等",
                 aliases=("PostgreSQL", "事务", "幂等", "SQL"),
                 why="工具写入、任务重复投递与并发执行需要数据库保障",
                 criterion="实现唯一约束防重并解释并发与回滚行为", action="practice"),
            node("llm-api", "LLM API / Token / 重试",
                 aliases=("LLM API", "Token", "流式响应", "Tool Schema"),
                 why="推理费用、上下文边界和 429/超时必须可控",
                 criterion="独立说明消息与工具 Schema、退避、流式与费用边界", action="practice"),
        ],
    },
    {
        "key": "rag", "title": "RAG 与文档证据",
        "objective": "区分语义相关性与业务事实的硬身份约束",
        "exit_criteria": "用 10–20 个真实问题评测召回与证据，定位一个错型号案例",
        "nodes": [
            node("rag-retrieval", "Chunk / Embedding / 混合检索",
                 aliases=("Chunk", "Embedding", "Dense Retrieval", "BM25", "RRF"),
                 why="检索候选质量决定后续证据是否可能正确",
                 criterion="用例子解释 Dense、BM25、RRF 和 Rerank 的取舍", action="learn",
                 prereqs=("python-fastapi",)),
            node("rag-identity", "精确型号与可追溯证据",
                 aliases=("原文证据", "Metadata Filter", "产品型号", "DocumentIR", "TableIR"),
                 why="语义相近不代表型号或合同版本相同",
                 criterion="通过 ID/版本过滤证据并独立定位错误引用", action="practice",
                 prereqs=("rag-retrieval",)),
            node("rag-evaluation", "RAG 评测与错误分析",
                 aliases=("Recall@k", "MRR", "RAG 评测"),
                 why="需要用对照集检验准确性，而非只看回答流畅度",
                 criterion="亲自运行小评测集并解释一次召回/引用失败", action="practice",
                 prereqs=("rag-identity",)),
        ],
    },
    {
        "key": "agent", "title": "Tool Calling / Agent Runtime",
        "objective": "写得出最小工具调用循环，能定位执行边界",
        "exit_criteria": "测试无效参数、权限拒绝、超时和重复写入",
        "nodes": [
            node("tool-calling", "Tool Calling / Schema 校验",
                 aliases=("Tool Calling", "Function Calling", "Tool Schema"),
                 why="模型选择工具不等于应用授权执行工具",
                 criterion="不依赖框架写最小工具循环和 Schema/权限测试", action="practice",
                 prereqs=("llm-api",)),
            node("agent-runtime", "LangGraph 状态 / Checkpoint",
                 aliases=("LangGraph", "Agent Runtime", "Checkpoint"),
                 why="多步任务需要可恢复状态、取消和预算控制",
                 criterion="解释状态流并复现一次工具失败后的恢复", action="practice",
                 prereqs=("tool-calling",)),
            node("agent-safety", "提示注入 / 工具授权",
                 aliases=("Prompt Injection", "工具权限", "Agent 安全"),
                 why="外部工具结果不可信，需要应用层校验",
                 criterion="对恶意工具输出做一次拒绝执行测试", action="practice",
                 prereqs=("tool-calling",)),
        ],
    },
    {
        "key": "system", "title": "可靠系统与多存储",
        "objective": "把真实项目代码、数据一致性和部署回滚连成因果链",
        "exit_criteria": "展示一条可复核的故障排查与数据一致性案例",
        "nodes": [
            node("queues-outbox", "任务队列 / Outbox / 幂等",
                 aliases=("Celery", "Redis", "Outbox"),
                 why="重试、重复投递和崩溃恢复是服务端关键",
                 criterion="独立解释一次重试恢复并验证不会重复写", action="practice",
                 prereqs=("sql-transaction",)),
            node("multistore", "PG / Qdrant / MinIO 一致性",
                 aliases=("Qdrant", "MinIO", "多存储", "Source Claim Evidence"),
                 why="业务数据和检索索引的可重建性需要清楚边界",
                 criterion="画出一次数据写入、索引失败和重建的处理流程", action="practice",
                 prereqs=("queues-outbox",)),
            node("routing-ops", "模型路由 / VPS / Docker",
                 aliases=("Jev", "模型路由", "Docker", "Linux"),
                 why="实际服务要有成本、日志排查、备份和回滚策略",
                 criterion="对一次真实线上故障提供日志、原因及恢复步骤", action="practice",
                 prereqs=("llm-api",)),
        ],
    },
    {
        "key": "interview", "title": "项目答辩与迁移验收",
        "objective": "把自述、代码、可复现实验严格分离",
        "exit_criteria": "完成两次项目讲解，提供能复核的测试与迁移依据",
        "nodes": [
            node("project-defense", "投标系统与启问项目答辩",
                 aliases=("项目答辩", "面试复盘"),
                 why="简历写了什么就要能说出数据流、权衡和局限",
                 criterion="独立进行 5–10 分钟演示并回答至少三次追问", action="practice"),
            node("transfer", "跨场景举一反三",
                 aliases=("跨场景迁移", "举一反三"),
                 why="检验原则能否迁移到合同版本和异步消息等新任务",
                 criterion="给出可复核的跨场景正确与失败边界", action="practice",
                 prereqs=("rag-identity", "queues-outbox")),
        ],
    },
]

ENGLISH_STAGES = [
    {
        "key": "english-diagnostic", "title": "英语基础摸底",
        "objective": "区分词汇、句型、听力和独立输出，不假设已经掌握",
        "exit_criteria": "独立完成词汇/句型与简短表达的初测",
        "nodes": [
            node("english-words", "词根与高频词汇", aliases=("词根词缀", "Vocabulary"),
                 why="建立高频表达的词义基础",
                 criterion="不看提示复述词义并在新句中使用"),
            node("english-grammar", "基础句型与语法", aliases=("基础句型", "Grammar"),
                 why="构建可重复使用的造句结构",
                 criterion="独立解释句子结构并造出不同主语的句子"),
        ],
    },
    {
        "key": "english-core", "title": "理解与表达",
        "objective": "把词汇和句型迁移到真实输入输出",
        "exit_criteria": "在未看提示的情况下完成短句复述和表达",
        "nodes": [
            node("english-listening", "听力与跟读", aliases=("听力", "Listening"),
                 why="提升对真实语速的理解", criterion="听懂短音频并复述主要意思", action="practice",
                 prereqs=("english-words",)),
            node("english-speaking", "口语与写作", aliases=("口语", "Speaking", "Writing"),
                 why="可用于日常交流和英文工作沟通", criterion="独立输出一段简短表达并解释错误", action="practice",
                 prereqs=("english-grammar",)),
        ],
    },
    {
        "key": "english-transfer", "title": "情境复习与迁移",
        "objective": "在新句型和工作场景中灵活使用旧知识",
        "exit_criteria": "间隔复测并完成一次新场景对话",
        "nodes": [
            node("english-review", "主动回忆与间隔复习", aliases=("主动回忆", "Spaced Repetition"),
                 why="单次记住不等于长期提取", criterion="跨天无提示复述前次知识", action="review"),
            node("english-context", "工作沟通情境应用", aliases=("English Communication",),
                 why="把词句从练习转为真实使用", criterion="在陌生工作情境完成自主口头/书面表达", action="practice",
                 prereqs=("english-speaking",)),
        ],
    },
]


def direction_for_goal(title: str) -> str:
    title = (title or "").lower()
    if any(k in title for k in ("英语", "english", "ielts", "雅思", "托福", "toefl")):
        return "english"
    if any(k in title for k in ("ai", "agent", "rag", "llm", "智能体", "大模型", "人工智能", "投标", "标书")):
        return "ai_application"
    return "general"


def roadmap_template(direction: str, goal_title: str = "") -> dict[str, Any]:
    if direction == "ai_application":
        return {"key": direction, "title": "AI 应用开发 / Agent / RAG",
                "stages": AI_STAGES, "kind": "curated_pilot"}
    if direction == "english":
        return {"key": direction, "title": "英语学习与表达",
                "stages": ENGLISH_STAGES, "kind": "curated_pilot"}
    # Unknown goals must not be misrepresented as an AI course.
    goal = (goal_title or "自定义学习目标").strip()[:80]
    return {
        "key": "general", "title": goal,
        "kind": "conservative_fallback",
        "stages": [
            {"key": "custom-diagnostic", "title": "目标与基础诊断",
             "objective": "明确真实目标、已有证据和能力缺口",
             "exit_criteria": "用户独立描述目标与已知/未知内容",
             "nodes": [
                 node("custom-goal", "澄清目标与验收", why=f"确认「{goal}」需要的可验证结果",
                      criterion="用自己的话描述成功条件及实际证据"),
                 node("custom-baseline", "已知与待诊断清单", why="避免模型推断你已掌握",
                      criterion="逐项记录独立回答与无法判断的内容"),
             ]},
            {"key": "custom-practice", "title": "最小学习与独立练习",
             "objective": "选择一项真实的学习缺口进行练习",
             "exit_criteria": "能独立完成一次贴合目标的最小任务",
             "nodes": [
                 node("custom-learning", "概念理解与最小实践", why=f"只围绕「{goal}」已有证据展开",
                      criterion="解释核心概念并完成一次独立练习", action="learn"),
             ]},
            {"key": "custom-review", "title": "复盘与验收",
             "objective": "检查一次独立迁移与跨天复习",
             "exit_criteria": "给出可复核证据与仍需补充的问题",
             "nodes": [
                 node("custom-validation", "独立验收与复盘", why="学过不等于会做",
                      criterion="独立演示成果并指出至少一个失败边界", action="practice"),
             ]},
        ],
    }
