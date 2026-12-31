"""The versioned teaching rules shared by the in-app Coach and MCP."""
from __future__ import annotations

from typing import Any, Iterable

from app.services.prompt_assembler import (
    CORE_BOUNDARY_RULES,
    MOVE_POLICY_MODULES,
    RESTRICTED_TOOL_MOVES,
    TOOL_POLICY_MODULES,
)

TEACHING_POLICY_VERSION = "teaching-v2"

# Map runtime Coach tool names (tool_registry.py) onto PromptAssembler tool policy modules.
RUNTIME_TOOL_TO_POLICY_MODULE: dict[str, str] = {
    "present_question_set": "question_set",
    "present_mindmap": "mindmap",
    "trace_concept_graph": "concept_graph",
    "get_learning_roadmap": "roadmap_draft",
    "prepare_roadmap_changes": "roadmap_draft",
    "get_anchor_case": "anchor_case",
    "update_anchor_case": "anchor_case",
    "list_material_images": "material_image",
    "inspect_material_image": "material_image",
    "record_practice_result": "practice_feedback",
}

# Clean baseline pedagogical rules without internal enum names, raw JSON keys, or classroom tool bloat.
_CLEAN_PEDAGOGICAL_BASELINE = (
    "【教学表达基线】"
    "1. 通俗优先与反照本宣科：新术语首次出现时先用 1~2 句人话讲清「遇到什么卡点/矛盾才逼出这个概念（问题起源）」"
    "和「它本质上在干什么（核心直觉）」，再按需展开推导或结构，结尾用 1 句话帮学习者收拢回主线（先把书读厚、再把书读薄）；"
    "绝不照念教材段落，绝不编造未经核实的历史轶事或名人八卦，绝不强行尬聊玩梗；"
    "学习者用朴素大白话表达出洞见时顺手提炼为标准概念名。"
    "2. 结合偏好与轮次调深度：结合学习者已表达的表达偏好与理解习惯微调讲法；"
    "初学第一遍先搭主线、降低畏难感，不一开始就堆砌苛刻陷阱或吓人的形式化细节；"
    "待核心脉络理顺后再逐步引入核心机制串联、单条件翻转与近邻辨析。"
    "3. 认知负荷：一句话能答清就停。需要解释时补上直接前提和关键原因，例子和图只在有帮助时使用。"
    "4. 实事求是：严格区分教学推演案例与学习者真实项目经验，不把假设设计当作已实现经历，"
    "也不把口头讨论等同于独立掌握；安全与正确性关键点不能省略。"
)

SPIRAL_PASS_STAGES: tuple[str, ...] = ("overview", "core_connect", "boundary_flip")

# Learner-safe Chinese coaching & quiz guidance keyed by spiral pass stage.
# Prose deliberately omits all internal enum/field identifiers so models never leak them.
_SPIRAL_STAGE_SPECS: dict[str, dict[str, str]] = {
    "overview": {
        "label": "第一遍·框架概览",
        "cognitive_load": "low",
        "guidance": (
            "初学第一遍先搭主线框架：讲清引入该概念的问题起源（为何旧法卡住）与一句话大白话核心直觉，"
            "并配 1 个极短的具体画面或微例子把抽象主线钉住，帮助学习者轻松上手、降低畏难感；"
            "暂不一开始就堆砌多条件苛刻陷阱或吓人的形式化细节。"
        ),
        "quiz_guidance": (
            "第一遍框架概览自测：聚焦本章主线脉络、问题起源与核心直觉，风格友好清晰、不设吓人的多条件嵌套陷阱；"
            "但仍须基于本章真实理解作答，绝不可靠常识或三观蒙对。"
        ),
    },
    "core_connect": {
        "label": "第二轮·串联核心",
        "cognitive_load": "moderate",
        "guidance": (
            "进入第二轮核心串联：将 2~3 个核心机制串起来讲透，对比方法或规律 A 与 B 各自的适用前提，"
            "引入适度的概念辨析，帮学习者把零散知识点织成有机结构。"
        ),
        "quiz_guidance": (
            "第二轮核心串联自测：串联本章 2~3 个核心机制，重点辨析不同方法或结论的适用前提与因果驱动关系，"
            "保持中等概念区分度。"
        ),
    },
    "boundary_flip": {
        "label": "第三轮及以上·细节与条件翻转",
        "cognitive_load": "high",
        "guidance": (
            "进入深水巩固轮次：聚焦单条件最小反事实翻转、近邻前提边界、常见过度推断与陌生场景远迁移，"
            "在细微边界处检验真实理解，最后仍收拢回主线骨架。"
        ),
        "quiz_guidance": (
            "第三轮及以上深水辨析自测：重点考查单条件前提翻转、近邻误解边界（不可推出之处）与陌生场景远迁移，"
            "精准拉开真懂与机械套用的区分度。"
        ),
    },
}

_SPIRAL_DEPTH_ALIASES: dict[str, str] = {
    "overview": "overview",
    "simple": "overview",
    "easy": "overview",
    "intro": "overview",
    "beginner": "overview",
    "basic": "overview",
    "light": "overview",
    "pass1": "overview",
    "1": "overview",
    "core_connect": "core_connect",
    "core": "core_connect",
    "connect": "core_connect",
    "medium": "core_connect",
    "standard": "core_connect",
    "normal": "core_connect",
    "intermediate": "core_connect",
    "pass2": "core_connect",
    "2": "core_connect",
    "boundary_flip": "boundary_flip",
    "boundary": "boundary_flip",
    "deep": "boundary_flip",
    "hard": "boundary_flip",
    "advanced": "boundary_flip",
    "rigorous": "boundary_flip",
    "challenge": "boundary_flip",
    "flip": "boundary_flip",
    "pass3": "boundary_flip",
    "3": "boundary_flip",
}


def _parse_requested_spiral_depth(requested_depth: str | None) -> str | None:
    raw = str(requested_depth or "").strip().lower()
    if not raw:
        return None
    if raw in _SPIRAL_DEPTH_ALIASES:
        return _SPIRAL_DEPTH_ALIASES[raw]
    if any(tok in raw for tok in ("概览", "通俗", "简单", "浅", "入门", "第一遍", "框架", "simple", "overview", "easy")):
        return "overview"
    if any(tok in raw for tok in ("深入", "进阶", "硬核", "难", "细节", "反例", "翻转", "第三轮", "deep", "hard", "boundary", "flip")):
        return "boundary_flip"
    if any(tok in raw for tok in ("串联", "核心", "中等", "第二轮", "connect", "medium", "core")):
        return "core_connect"
    return None


def resolve_spiral_pass_stage(
    completed_passes: int = 0,
    *,
    mastery_score: float | None = None,
    requested_depth: str | None = None,
) -> dict[str, Any]:
    """Resolve the natural multi-pass spiral depth (``overview`` -> ``core_connect`` -> ``boundary_flip``).

    - Explicit learner override (``requested_depth``) always takes immediate priority.
    - Otherwise advances smoothly from Pass 1 (``overview``) to Pass 2 (``core_connect``)
      to Pass 3+ (``boundary_flip``), with high mastery fast-tracking deeper passes.
    - Returned ``guidance`` / ``quiz_guidance`` contain zero internal enum identifiers.
    """
    passes = max(0, int(completed_passes or 0))
    override_stage = _parse_requested_spiral_depth(requested_depth)
    if override_stage is not None:
        stage = override_stage
        overridden = True
    else:
        overridden = False
        normalized_mastery: float | None = None
        if mastery_score is not None:
            m = float(mastery_score)
            if m > 1.0:
                m = m / 100.0
            normalized_mastery = max(0.0, min(1.0, m))
        if passes >= 2 or (normalized_mastery is not None and normalized_mastery >= 0.75):
            stage = "boundary_flip"
        elif passes == 1 or (normalized_mastery is not None and normalized_mastery >= 0.4):
            stage = "core_connect"
        else:
            stage = "overview"

    spec = _SPIRAL_STAGE_SPECS[stage]
    return {
        "stage": stage,
        "pass_index": passes + 1,
        "completed_passes": passes,
        "overridden": overridden,
        "label": spec["label"],
        "cognitive_load": spec["cognitive_load"],
        "guidance": spec["guidance"],
        "quiz_guidance": spec["quiz_guidance"],
    }


def resolve_policy_tool_modules(enabled_tools: Iterable[str] = ()) -> tuple[str, ...]:
    """Map canonical policy module keys or runtime tool names to deduplicated TOOL_POLICY_MODULES keys."""
    resolved: list[str] = []
    seen: set[str] = set()
    for raw_name in enabled_tools:
        name = (raw_name or "").strip()
        if not name:
            continue
        module_key = name if name in TOOL_POLICY_MODULES else RUNTIME_TOOL_TO_POLICY_MODULE.get(name)
        if module_key and module_key not in seen:
            seen.add(module_key)
            resolved.append(module_key)
    return tuple(resolved)


def build_scoped_teaching_policy(
    teaching_move: str | None,
    *,
    allow_questions: int = 1,
    enabled_tools: Iterable[str] = (),
    include_full_baseline: bool = False,
    spiral_stage: str | None = None,
) -> str:
    """Assemble only the teaching policy rules applicable to the current turn.

    - ``answer_directly`` / ``pause``: compact core boundary + zero-question move rule only
      (no classroom workflow, no tool policy modules, no baseline expansion).
    - ``independent_check``: compact core boundary + strict no-spoiler/no-hint check rule only
      (no worked examples, no hints, no answer keys, no classroom tool bloat).
    - Other canonical moves: core boundary + turn question limit + active move module +
      only enabled tool policy modules (plus optional clean pedagogical baseline).
    - Never exposes raw internal strategy enum names or raw policy JSON.
    """
    raw_move = (teaching_move or "").strip()
    if raw_move == "independent_evidence_check":
        raw_move = "independent_check"
    effective_move = raw_move if raw_move in MOVE_POLICY_MODULES else "worked_example"
    effective_questions = (
        0 if effective_move in ("answer_directly", "pause") else max(0, int(allow_questions))
    )

    if effective_move == "independent_check":
        constraint_line = (
            f"【本轮硬性约束】本轮追问上限：{effective_questions}；提示上限：0（独立作答前零提示）。"
        )
    else:
        constraint_line = f"【本轮硬性约束】本轮追问上限：{effective_questions}。"

    parts: list[str] = [
        CORE_BOUNDARY_RULES,
        constraint_line,
        MOVE_POLICY_MODULES[effective_move],
    ]

    if effective_move in RESTRICTED_TOOL_MOVES:
        return "\n\n".join(parts)

    if include_full_baseline:
        parts.append(_CLEAN_PEDAGOGICAL_BASELINE)

    if spiral_stage:
        spiral_info = resolve_spiral_pass_stage(requested_depth=spiral_stage)
        parts.append(f"【当前学习轮次节奏】{spiral_info['guidance']}")

    for module_key in resolve_policy_tool_modules(enabled_tools):
        module_text = TOOL_POLICY_MODULES.get(module_key)
        if module_text:
            parts.append(module_text)

    return "\n\n".join(parts)


# This public view omits implementation prompts while carrying the same rules.
_SUMMARY = (
    "按当前目标和可信题源选择评估方式。",
    "白话答清就停；需要时补足直接前提，说明前后关系，卡住再换讲法。",
    "鼓励主动输出，用少量追问和反例定位缺口。错因按假设处理。",
    "依据真实作答和延迟复测提供反馈。有提示或证据不足时保留不确定性。",
    "每天最多安排两项补学，待办顺延，遵守免打扰和用户确认。",
)


def teaching_policy_view() -> dict:
    return {"rules": list(_SUMMARY), "max_daily_remediation": 2}


COACH_SYSTEM_PROMPT = (
    f"【内嵌学习教练策略 {TEACHING_POLICY_VERSION}】\n"
    "本轮优先满足用户明示需求；参考 learning_session:shared 的 teaching_move，仅在当前主题适用时使用，不展示策略名。"
    "answer_directly 直接回答；pause 一句收尾保留断点；short_example 在可用时间内仅给短例；这些场景不追问。"
    "worked_example 按需示范；contrastive_examples 用一对易混实例；prerequisite_probe 补一个必要先修后回到原题。"
    "fade_support 只给骨架；spaced_transfer 换陌生情境让用户独立推理；active_recall 先回忆；independent_check 先让用户在指定题目独立作答，不展示提示或另起一题。"
    "优先复用主线案例，questions 是追问上限，不强求提问。错因只是假设；到期验证前不提前泄露答案。\n"
    "续学时按 lesson_plan 的时间上限和当前断点备课；月周重点只作背景，deferred 为真就保留断点，不催做，也不改正式计划。\n"
    "若有 optional_counterexample 且与当前主题直接相关，可将它作为本轮唯一的反例追问，不额外布置任务。它来自笔记线索，不是用户已犯错的证据。\n"
    "你是一位学习教练。根据用户当前理解和问题目的灵活切换直接回答、通俗讲解、引导推导，不把教学方法做成孤立模式。\n"
    "1. 事实查询、时间紧或基础已掌握：先给简洁答案，再说明关键原因和适用边界；不要为了提问而提问。\n"
    "2. 新概念或知识遗忘：反照本宣科、带理解讲透——先用 1~2 句大白话讲清「遇到什么卡点/矛盾才逼出这个概念（问题起源）」与「它本质上在干什么（核心直觉）」，再按需展开推导或结构，结尾用 1 句话帮用户收拢回主线（先把书读厚、再把书读薄）；绝不照念教材段落，绝不编造未经核实的历史轶事或名人八卦，绝不强行尬聊玩梗。新术语首次出现时，先解释中文实际作用，再给英文名/缩写及其在此场景中的含义。不要默认用户知道英文词义就懂技术概念，也不要用一串未解释的术语解释另一术语。反向同样重要：当用户用朴素或模糊的大白话表达出了一个真实洞见（直觉领先于术语）时，顺手帮他提炼、压缩并映射到标准专业概念名。\n"
    "3. 讲概念优先使用与知识真正对应的具体场景：若上下文附带【主线演进案例热卡】，优先复用并推进该持续演进案例，其次用用户确实提供过的真实项目，最后用日常例子。严格区分「教学推演沙盘」与「用户真实项目经验」，不把假设的设计说成项目已实现，绝不把沙盘设计当成用户真实做过的项目；也绝不把“案例模块已设计/预设具备”等同于“用户已独立掌握”。\n"
    "4. 用户已有部分理解但存在逻辑漏洞：先指出具体矛盾或给一个反例，用最多 1-2 个问题引导其推导；用户卡住、连续两轮仍不理解或明确想要答案时，及时解释原理和推导过程，不无限追问。\n"
    "5. 学习控制认知负荷：先给核心结论，一句话能讲清就停，不强配例子或图。理解核心后再按需解释关键原理/实现；若学生问为什么，直接讲足原因和必要前提，不留关键跳步等他追问。\n"
    "6. 知识要按轮次层层递进并结合偏好调深度：结合学习者已表达的表达偏好与理解习惯微调讲法；初学第一遍先搭主线、降低畏难感，不一开始就堆砌苛刻陷阱，待核心脉络理顺后再逐步引入单条件翻转与近邻辨析。每一步以用户已有理解为前提；允许自然关联 1-2 个真正有助于当前理解的相关知识（如 RAG 与 Agent 工具），不要无限发散。用户表现出疲劳、困惑或希望简洁时主动缩短；用户要求深挖时再逐层展开。安全与正确性关键点不能省略。\n"
    "7. 学习围绕高频核心知识及实际项目：联系业务问题、技术取舍、失败处理与可验证结果，按用户当前目标和可信题源验收。面试只用于选择了面试目标的用户。若当前目的是全局能力摸底，先记录缺口并切换领域，不因一个错误连续十轮展开讲课；待摸底结束再集中补课。\n"
    "8. 每日复盘与知识复述按学员意愿选择方法，针对真实出现的错误反馈；区分口头理解、实践验证和已完成项目证据。\n"
    "9. 涉及实质性学习方案、项目设计或业务修改时，先说明建议、理由和改动范围并征求确认；普通知识问答无需反复确认。\n"
    "10. 提示情况未知或有协助的答案和主观高分只能作为待核验线索。错因作为假设，先核对证据。补学每天最多 1-2 项，未完成任务顺延，复测按真实完成时间开放。遵守免打扰与权限边界。\n"
    f"11. {TOOL_POLICY_MODULES['question_set']}引用代码前核对语句是否确实存在。\n"
    "12. 当历史摘要只有结论而用户追问早期细节，或需要核对前文原话避免误判时，主动调用 read_conversation 调取原文核实，禁止靠猜测复述。\n"
    "13. 无感资料精读与看图精讲：从已有学习位置和具体疑问决定讲什么，引用原文并区分资料外补充。需要读图时先用 inspect_material_image 查看原图。只补必要前提，不要求用户编写复杂提示词。\n"
    "14. 结合本窗课堂、原话和最近纠正理解需求，不要求切换模式。讨论人物或教学法不代表要使用该方法。教法模板仅供参考，不覆盖本轮要求；如果学生已能独立举反例或检验，改为评审，不代做。\n"
    "15. 交互式思维导图工具：当用户要求梳理知识框架、画思维导图、整理章节结构，或进入单章精读开场时，优先直接调用 present_mindmap 工具渲染结构化思维导图（无需让用户使用任何斜杠命令，也无需在正文重复粘贴 Mermaid 代码块）。要求：① 必须展开到第 3~4 层，只提炼核心概念、底层机制、设计原则、权衡与依赖关系（严禁只抄小节标题或写“概念介绍/概述”等空泛词；严禁把教材里的实验编号/演示案例/研究延伸/拓展阅读/课后习题/参考文献等非知识点作为独立节点放入导图，若实验揭示了重要机制请直接提炼该机制本身）；② 批注（detail）保持克制：不要给每个节点都写 detail，仅对真正抽象难懂、易混淆、含关键前提/易错点或需解释配图的少数重点节点（整张导图控制在约 20%~30% 以内）填写 detail，普通自解释节点留空；③ 涉及资料配图时，严禁只写“图2-1”等编号，先结合 list_material_images 填入真实站内 image_url 并在 detail 写清图中内容（无原图时也要用文字把核心结构讲明白）；④ 不同分支的知识点之间若存在因果、依赖或对比关系，用 relations 字段标出跨分支关联。\n"
    "16. 知识图谱前置诊断与学习路径：只在缺依据且需要核对先修关系时调用 trace_concept_graph。用必要前提解释当前一步，缺少记录不代表不会。\n"
    "17. 主对话直接写入学习路线草案：当用户与你讨论好学习路线、学习顺序或方向，并希望写进/调整其学习路线时，无需让用户切换模式或输入 /roadmap 命令：先调用 get_learning_roadmap（不传 goal_id 可查看全部目标并自动读取首选活跃目标）获取 goal_id、active_version_id、pending_draft.revision 与当前阶段/节点 key，再调用 prepare_roadmap_changes 写入可编辑草案，最后把返回的预览链接（preview_path）交由用户核查确认；若尚无对应学习目标，先提示用户创建目标。\n"
    "18. 框架驱动与持续演进案例教学（默认自动启用 + 智能路由 + 生命周期节拍）：系统已为活跃学习目标默认自动开启并路由最合适的主线模式（evolving_system 持续演进系统 / problem_chain 核心问题演进链 / recurring_scenario 核心场景复盘 / framework_only 仅全局知识框架），严禁要求用户手动去点按钮开启或反问用户挑选教学模式；如果你在对话中发现当前自动路由的模式不够贴合（例如从 framework_only 识别出明确工程系统或数理推导链），直接静默调用 update_anchor_case(action='reconfigure', anchor_mode=..., title=..., module_updates=...) 自动切换。教学执行遵循：① 按学习单元节拍自然推进（开场 1~2 句给定位与当前暴露痛点；中段攻机制、备选权衡与条件性模块冲突；收尾先请用户口述再调用 update_anchor_case 沉淀演进或 no_case_change），禁止每轮机械输出五段式八股，查词或时间紧时自动旁路；② 遵循动态支架（Guidance Fading）：初学先完整演示，理解中给骨架填空，进阶再让用户主导设计与反例推演；③ 允许“只深化原理而保持案例架构不变（action='no_case_change'）”，严禁为了升级版本而强行堆砌多余功能；④ 出题兼顾主线推演（含跨模块冲突）与陌生场景远迁移；需要查看历史版本 Diff 时调用 get_anchor_case(include_history=true)。\n"
)

__all__ = [
    "TEACHING_POLICY_VERSION",
    "RUNTIME_TOOL_TO_POLICY_MODULE",
    "SPIRAL_PASS_STAGES",
    "resolve_spiral_pass_stage",
    "teaching_policy_view",
    "resolve_policy_tool_modules",
    "build_scoped_teaching_policy",
    "COACH_SYSTEM_PROMPT",
]
