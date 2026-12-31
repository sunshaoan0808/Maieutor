"""试点阶段 4-5 验收口径（纯函数，无 IO / 无 DB / 不调模型）。

仅对 solder-case 与 solder-defense 两个节点追加验收口径。
其他节点（含 solder-fem, solder-scenario 等阶段 1-3 节点）一律返回 None。
"""
from __future__ import annotations

PILOT_STAGE_KEYS = ("solder-case", "solder-defense")

# 中文口径文本
_SOLDER_CASE_PROMPT_ZH = """【试点阶段验收口径】

以上口径优先于通用评分倾向；未满足即 score 不得 ≥80。

本节点（solder-case）为「真实工况选型案例」，必须逐条检查以下五要素：
1. 真实工况：载荷类型、温度循环/工作范围、材料与结构/尺寸约束（至少 2 项具体数值或范围，带单位）；
2. 选型/方法依据：为什么选该寿命模型/方法，并说明其适用边界；
3. 量化输入：模型输入参数与单位；
4. 验证对照：试验 / 仿真 / 现场证据至少一种对照及结论；
5. 失效风险与缓解：主要失效模式与控制措施。

评分规则：
- 缺任一要素，gaps 必须逐条点明缺的是哪个要素，且 score 上限 79（不通过）；
- 五要素齐全且有量化证据才可 ≥80。
"""

_SOLDER_DEFENSE_PROMPT_ZH = """【试点阶段验收口径】

以上口径优先于通用评分倾向；未满足即 score 不得 ≥80。

本节点（solder-defense）为「费曼复述与边界追问」，必须逐条检查以下三要素：
1. 复述必须呈现完整因果链（工况/载荷 → 应力/应变 → 损伤累积 → 失效机制/寿命），只堆术语或线性复读教材不算掌握；
2. 必须给出至少三条边界：参数/工况适用边界；模型或结论失效边界（或反例）；跨材料/跨工况迁移限制；
3. 若产出像直接照抄原文、或只罗列名词而无因果推理，gaps 点名并 score 上限 79；缺因果链或边界不足三条同样 ≤79。
"""

# 英文版本（要点与中文完全一致）
_SOLDER_CASE_PROMPT_EN = """【Pilot Stage Acceptance Criteria】

The above criteria take precedence over general scoring tendencies; failure to meet them means score must not be ≥80.

This node (solder-case) is the "Real Operating Condition Selection Case", which must verify the following five elements:
1. Real Operating Conditions: Load type, temperature cycle/working range, material and structural/size constraints (at least 2 specific numerical values or ranges with units);
2. Selection/Method Justification: Why this life model/method was selected, and its applicability boundaries;
3. Quantified Inputs: Model input parameters with units;
4. Validation Comparison: At least one comparison with experiment / simulation / field evidence and its conclusion;
5. Failure Risks & Mitigations: Primary failure modes and control measures.

Scoring rules:
- Missing any element: gaps must explicitly identify which element is missing, and score capped at 79 (fail);
- All five elements present with quantitative evidence required for score ≥80.
"""

_SOLDER_DEFENSE_PROMPT_EN = """【Pilot Stage Acceptance Criteria】

The above criteria take precedence over general scoring tendencies; failure to meet them means score must not be ≥80.

This node (solder-defense) is the "Feynman Recap & Boundary Challenge", which must verify the following three elements:
1. The recap must present a complete causal chain (conditions/loads → stress/strain → damage accumulation → failure mechanism/life), merely stacking jargon or linearly reciting textbook does not count as mastery;
2. Must provide at least three boundaries: parameter/condition applicability boundaries; model or conclusion failure boundaries (or counterexamples); cross-material/cross-condition transfer limitations;
3. If output appears to directly copy source text, or only lists terms without causal reasoning, gaps must call this out and score capped at 79; missing causal chain or fewer than three boundaries also ≤79.
"""


def pilot_stage_for(node_key: str | None) -> str | None:
    """精确匹配 solder-case / solder-defense 才返回该 key，否则 None（绝不做前缀匹配）。"""
    if node_key in PILOT_STAGE_KEYS:
        return node_key
    return None


def pilot_stage_prompt(node_key: str | None, locale: str | None = None) -> str | None:
    """阶段 4/5 返回追加给评估模型的验收口径文本；其他节点/None 返回 None。"""
    stage = pilot_stage_for(node_key)
    if stage is None:
        return None

    # locale 以 "en" 开头时给英文版本，否则中文
    is_en = locale is not None and locale.lower().startswith("en")

    if stage == "solder-case":
        return _SOLDER_CASE_PROMPT_EN if is_en else _SOLDER_CASE_PROMPT_ZH
    elif stage == "solder-defense":
        return _SOLDER_DEFENSE_PROMPT_EN if is_en else _SOLDER_DEFENSE_PROMPT_ZH
    return None