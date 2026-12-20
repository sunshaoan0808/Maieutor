"""Curated *skill* roadmap templates, not assessments or persisted user plans.

The shell is identical across learning directions. The templates only supply
candidate topics and **advisory** ordering; they are not confirmed ConceptEdges.
Document basis: docs/learning/2026-11-14_personalized-learning-roadmap-design-v1.md
"""
from __future__ import annotations

from typing import Any

from app.services.goal_topics import mentions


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
        "objective": "通过一个假设任务了解应用架构、证据引用和运行边界",
        "exit_criteria": "完成主要技术方向的独立短答，未知项明确标为待评估",
        "nodes": [
            node("diagnostic-architecture", "应用架构与数据流",
                 aliases=("AI Coding", "项目架构"), why="区分模型生成与应用实际执行的步骤",
                 criterion="假设做一个问答应用，描述从提问到回复的数据流、一个异常路径及最小测试"),
            node("diagnostic-documents", "文档证据与多存储摸底",
                 aliases=("文档解析",), why="检查检索结果是否支持回答中的结论",
                 criterion="给出一个引用错配的例子，说明怎样回到原文核对"),
            node("diagnostic-routing", "模型路由与部署摸底",
                 aliases=("模型路由", "Docker", "Linux"), why="区分服务故障与模型能力限制",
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
        "exit_criteria": "用一组可复核的问题评测召回与证据，定位一处引用错误",
        "nodes": [
            node("rag-retrieval", "Chunk / Embedding / 混合检索",
                 aliases=("Chunk", "Embedding", "Dense Retrieval", "BM25", "RRF"),
                 why="检索候选质量决定后续证据是否可能正确",
                 criterion="用例子解释 Dense、BM25、RRF 和 Rerank 的取舍", action="learn",
                 prereqs=("python-fastapi",)),
            node("rag-identity", "来源标识与可追溯证据",
                 aliases=("原文证据", "Metadata Filter"),
                 why="语义相近不代表来源或版本相同",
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
        "objective": "用可复现实验关联数据一致性和部署回滚",
        "exit_criteria": "展示一条可复核的故障排查与数据一致性案例",
        "nodes": [
            node("queues-outbox", "任务队列 / Outbox / 幂等",
                 aliases=("Celery", "Redis", "Outbox"),
                 why="重试、重复投递和崩溃恢复是服务端关键",
                 criterion="独立解释一次重试恢复并验证不会重复写", action="practice",
                 prereqs=("sql-transaction",)),
            node("multistore", "数据库与检索索引一致性",
                 aliases=("多存储", "索引一致性"),
                 why="业务数据和检索索引的可重建性需要清楚边界",
                 criterion="画出一次数据写入、索引失败和重建的处理流程", action="practice",
                 prereqs=("queues-outbox",)),
            node("routing-ops", "模型路由 / VPS / Docker",
                 aliases=("模型路由", "Docker", "Linux"),
                 why="实际服务要有成本、日志排查、备份和回滚策略",
                 criterion="模拟一次服务故障，提供日志、原因及恢复步骤", action="practice",
                 prereqs=("llm-api",)),
        ],
    },
    {
        "key": "interview", "title": "方案讲解与迁移验收",
        "objective": "把自述、代码、可复现实验严格分离",
        "exit_criteria": "讲解方案，提供能复核的测试与迁移依据",
        "nodes": [
            node("project-defense", "自选场景的方案演示",
                 aliases=("项目答辩", "面试复盘"),
                 why="区分设想、亲自实现和已经测试的部分",
                 criterion="自选真实或假设任务，画出数据流，说明一项技术取舍并设计验证方法", action="practice"),
            node("transfer", "跨场景举一反三",
                 aliases=("跨场景迁移", "举一反三"),
                 why="检验原则能否迁移到条件变化后的新任务",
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


SOLDER_MATERIAL_KEYWORDS = ("焊点", "可靠性")

# Runtime resolves the learner's own material by title keywords; never hard-code
# chapter ids here because another learner may not own this material.
SOLDER_CHAPTER_ORDER = {
    "solder-scenario": 0,
    "solder-failure": 0,
    "solder-strain-model": 1,
    "solder-damage-accel": 2,
    "solder-fem": 3,
    "solder-wlcsp": 4,
    "solder-case": 5,
    "solder-defense": 5,
}


SOLDER_RELIABILITY_STAGES = [
    {
        "key": "solder-foundations",
        "title": "物理基础与失效模式",
        "objective": "先分清载荷场景、主导损伤机制与界面/几何约束，不急着套公式",
        "exit_criteria": "给定温度循环或高温贮存场景，能指出主导机制（热疲劳/蠕变/IMC 脆化）并说明依据",
        "nodes": [
            node(
                "solder-scenario", "载荷场景与主导损伤机制",
                aliases=("温度循环", "热疲劳", "蠕变", "随机振动", "寿命预测"),
                why="焊点寿命预测没有万能模型，选型首先取决于载荷场景和主导损伤机制",
                criterion="对比温度循环、高温长保温、随机振动三类场景，说出各自的主导损伤与关键因素",
            ),
            node(
                "solder-failure", "焊点失效机理与界面约束",
                aliases=("IMC", "界面脆化", "SAC", "焊点几何", "应力集中"),
                why="微缩后 IMC 占比升高、扩散路径缩短，失效可能转向界面脆性；几何与约束改变损伤集中",
                criterion="解释 IMC 增厚/界面脆化、焊点几何与应力集中如何改变寿命，并举一个失效边界案例",
                action="learn", prereqs=("solder-scenario",),
            ),
        ],
    },
    {
        "key": "solder-models",
        "title": "寿命模型与参数边界",
        "objective": "掌握 C-M、Engelmaier、Syed、Dasgupta+Miner、N-L 的假设、参数与适用条件",
        "exit_criteria": "能按工况选择模型家族，指出至少两个不可外推边界，并说明需要哪些标定数据",
        "nodes": [
            node(
                "solder-strain-model", "塑性应变与能量模型：C-M / Engelmaier / Syed",
                aliases=("Coffin-Manson", "Engelmaier", "Syed", "塑性应变", "蠕变应变能"),
                why="C-M 以塑性应变为核心，Syed 等显式纳入蠕变/能量损伤，模型必须匹配本构与焊点类型",
                criterion="说清 C-M 与 Engelmaier 的差异，解释 Syed 何时更合适，并指出参数标定来源",
                action="learn", prereqs=("solder-failure",),
            ),
            node(
                "solder-damage-accel", "累积损伤、相对位移与 N-L 加速模型",
                aliases=("Dasgupta", "Miner", "N-L", "Norris-Landzberg", "加速因子"),
                why="复杂载荷与贮存场景需要损伤累积以及温度/频率/保温时间的加速修正",
                criterion="比较 Dasgupta+Miner、Engelmaier 相对位移与 N-L 的输入参数，解释温度、频率、保温时间如何进入加速因子",
                action="learn", prereqs=("solder-strain-model",),
            ),
        ],
    },
    {
        "key": "solder-validation",
        "title": "仿真与试验闭环",
        "objective": "把模型放回有限元与加速试验中验证，理解模型-仿真-实验-修正闭环",
        "exit_criteria": "给定仿真与试验寿命，能设计对照、识别偏差来源并提出一次参数或网格修正",
        "nodes": [
            node(
                "solder-fem", "有限元建模与试验对照",
                aliases=("有限元", "FEM", "网格", "模型-仿真-实验-修正"),
                why="仿真寿命必须与加速试验特征寿命对照，才能判断模型是否可信",
                criterion="说明从建模到特征寿命的流程，列出至少三类偏差来源（本构/网格/边界或材料参数）并给出修正动作",
                action="practice", prereqs=("solder-damage-accel",),
            ),
            node(
                "solder-wlcsp", "WLCSP 加速试验与多尺度表征",
                aliases=("WLCSP", "菊花链", "原位表征", "EBSD", "改进 N-L"),
                why="升温速率与保温时间解耦、微观表征决定加速模型能否外推",
                criterion="解释 WLCSP 案例中改进 N-L 的动机，说明宏观寿命统计与微观机制解释如何互补",
                action="practice", prereqs=("solder-fem",),
            ),
        ],
    },
    {
        "key": "solder-defense",
        "title": "工程应用与验收",
        "objective": "面向真实工况独立选型、说明边界并通过费曼复述验收",
        "exit_criteria": "对给定封装/载荷场景独立写出模型选择、假设、试验计划与风险；能无提示讲给非专家并回答追问",
        "nodes": [
            node(
                "solder-case", "真实工况选型案例",
                aliases=("模型选型", "适用边界", "工程案例"),
                why="会背模型名称不等于会做工程判断",
                criterion="给定温度循环/贮存/振动组合，选出主模型与辅助模型，写明假设、参数来源、验证计划和一个不可外推情形",
                action="practice", prereqs=("solder-wlcsp",),
            ),
            node(
                "solder-defense", "费曼复述与边界追问",
                aliases=("费曼", "讲解验收", "边界条件"),
                why="真正掌握要能用自己的话讲清因果、假设和失效边界",
                criterion="不看资料用 5 分钟讲清一个寿命预测方案，并回答至少三次『为什么/什么时候不成立』追问",
                action="practice", prereqs=("solder-case",),
            ),
        ],
    },
]


def matches_pilot_material(title: str, direction: str = "solder_reliability") -> bool:
    """Whether a material title belongs to an opt-in pilot template."""
    template = roadmap_template(direction)
    raw_keywords = template.get("material_keywords")
    if not raw_keywords:
        return False
    lowered = (title or "").lower()
    return all(str(keyword).lower() in lowered for keyword in raw_keywords)


def direction_for_goal(title: str) -> str:
    title = (title or "").lower()
    if mentions(title, ("英语", "english", "ielts", "雅思", "托福", "toefl")):
        return "english"
    if any(k in title for k in ("焊点", "焊料", "solder", "电子封装可靠性")):
        return "solder_reliability"
    if any(k in title for k in ("ai", "agent", "rag", "llm", "智能体", "大模型", "人工智能", "投标", "标书")):
        return "ai_application"
    return "general"


# Candidate skill chains when there is no attached syllabus. The codes name the
# skill, not its ordinal, localized label, goal name or observed learner status.
_SKILL_CHAINS = (
    (("线性代数", "线代", "linear algebra"), (
        ("linear-combination", "向量与线性组合", "用两个给定向量表示一个目标向量，说明何时无解"),
        ("matrix-rank", "矩阵消元与秩", "对增广矩阵做消元，用秩判断方程组解的个数"),
        ("linear-map", "线性变换与基", "写出同一变换在两组基下的矩阵，代入同一向量核对结果"),
        ("eigenvectors", "特征值与特征向量", "算出一个二维矩阵的特征对并代回验证，解释几何意义"),
    )),
    (("临床医学", "临床诊断", "clinical medicine"), (
        ("history", "病史采集与危险信号", "阅读模拟病例，列出主诉、时间线、遗漏信息和需优先排查的危险信号"),
        ("differential", "鉴别诊断与证据", "对同一模拟病例比较两种解释，逐项标出支持和反对证据"),
        ("case-review", "检查结果与病例复核", "加入一项检查结果，说明判断如何变化以及仍需核实的条件"),
    )),
    (("django",), (
        ("django-view", "Django URL 路由与视图", "让一个视图响应参数化请求，用测试客户端验证成功与 404"),
        ("django-orm", "模型、迁移与 ORM 查询", "在测试库创建关联模型，运行迁移并断言查询返回的记录"),
        ("django-auth", "表单验证与访问控制", "分别用未登录和非所有者提交表单，验证拒绝写入且数据未变"),
        ("django-tests", "请求链路与回归测试", "串联视图和数据库，在测试库复现一次失败并提交可重复的回归测试"),
    )),
    (("法规", "法律", "法考", "立法", "regulation", "regulations"), (
        ("legal-scope", "法规效力与适用范围", "选择现行条文，核对颁布机关、生效日期、适用主体和例外"),
        ("legal-conditions", "要件与事实对照", "将假设案例的事实逐一对应到条文要件，标出缺少的证据"),
        ("legal-argument", "案例论证", "替换一项关键事实，引用条款并解释结论是否改变"),
    )),
    (("语法", "grammar"), (
        ("sentence", "句子成分与基本语序", "在三句目标语言例句中标出谓语和其他成分，归纳语序"),
        ("contrast", "句式辨析与改写", "对照肯定句和否定句，改写两句并说明形式与含义的差别"),
        ("expression", "情境表达", "独立写一段新对话，圈出并解释两处句式选择"),
    )),
)


def roadmap_template(direction: str, goal_title: str = "", *, legacy: bool = False) -> dict[str, Any]:
    if direction == "ai_application":
        return {"key": direction, "title": "AI 应用开发 / Agent / RAG",
                "stages": AI_STAGES, "kind": "curated_pilot"}
    if direction == "english":
        return {"key": direction, "title": "英语学习与表达",
                "stages": ENGLISH_STAGES, "kind": "curated_pilot"}
    if direction == "solder_reliability":
        return {"key": direction, "title": "焊点可靠性寿命预测（试点）",
                "stages": SOLDER_RELIABILITY_STAGES, "kind": "curated_pilot",
                "material_keywords": SOLDER_MATERIAL_KEYWORDS,
                "chapter_order": SOLDER_CHAPTER_ORDER}
    # Unknown goals must not be misrepresented as an AI course.
    goal = (goal_title or "自定义学习目标").strip()[:80]
    for terms, chain in _SKILL_CHAINS:
        if legacy or not mentions(goal, terms):
            continue
        stages = []
        for index, (key, title, criterion) in enumerate(chain):
            why = (f"先用「{goal}」中的具体例子核对起点。" if not index else
                   f"在「{chain[index - 1][1]}」的基础上，检验能否独立应用。")
            stages.append({
                "key": f"stage-{key}", "title": title, "objective": why, "exit_criteria": criterion,
                "nodes": [node(key, f"{goal} · {title}" if not index else title, aliases=(title,),
                               why=why, criterion=criterion, action="diagnose" if not index else "learn",
                               prereqs=(chain[index - 1][0],) if index else ())],
            })
        return {"key": direction, "title": goal, "kind": "skill_chain", "stages": stages}
    return {
        "key": "general", "title": goal,
        "kind": "conservative_fallback",
        "stages": [
            {"key": "custom-diagnostic", "title": "目标与基础诊断",
             "objective": "明确真实目标、已有证据和能力缺口",
             "exit_criteria": "用户独立描述目标与已知/未知内容",
             "nodes": [
                 node("custom-goal", "澄清目标与验收" if legacy else f"{goal} · 目标与验收", why=f"确认「{goal}」需要的可验证结果",
                      criterion="用自己的话描述成功条件及实际证据"),
                 node("custom-baseline", "已知与待诊断清单", why="避免模型推断你已掌握",
                      criterion="逐项记录独立回答与无法判断的内容"),
             ]},
            {"key": "custom-practice", "title": "最小学习与独立练习",
             "objective": "选择一项真实的学习缺口进行练习",
             "exit_criteria": "能独立完成一次贴合目标的最小任务",
             "nodes": [
                 node("custom-learning", "概念理解与最小实践" if legacy else f"{goal} · 实例辨析", why=f"只围绕「{goal}」已有证据展开",
                       criterion="解释核心概念并完成一次独立练习" if legacy else f"给出「{goal}」的一个实例和一个反例，说明决定差异的条件", action="learn"),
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
