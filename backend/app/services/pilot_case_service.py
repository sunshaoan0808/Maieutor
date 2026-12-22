"""阶段 4（solder-case）五要素清单（纯函数，无 IO / 无 DB / 不调模型）。

仅对 solder-case 节点追加验收清单；其他节点返回 None。
"""
from __future__ import annotations

from typing import Iterable, Sequence

PILOT_CASE_STAGE = "solder-case"

# 规范顺序固定的五要素 key 与中英文标签
CASE_ELEMENT_KEYS: tuple[str, ...] = (
    "conditions",   # 真实工况
    "basis",        # 选型依据
    "inputs",       # 量化输入
    "validation",   # 验证对照
    "risks",        # 失效风险与缓解
)

CASE_LABELS: dict[str, dict[str, str]] = {
    "zh": {
        "conditions": "真实工况",
        "basis": "选型依据",
        "inputs": "量化输入",
        "validation": "验证对照",
        "risks": "失效风险与缓解",
    },
    "en": {
        "conditions": "Real Operating Conditions",
        "basis": "Selection Basis",
        "inputs": "Quantified Inputs",
        "validation": "Validation Comparison",
        "risks": "Failure Risks & Mitigations",
    },
}

_MIN_ANSWER_LEN = 2
_MAX_ANSWER_LEN = 2000

def _lang(locale: str | None) -> str:
    return "en" if str(locale or "").lower().startswith("en") else "zh"

def case_labels(locale: str | None = None) -> dict[str, str]:
    """返回按规范顺序的五要素标签映射（key -> label）。"""
    return dict(CASE_LABELS[_lang(locale)])

def _clean(value: str | None) -> str:
    return str(value).strip() if isinstance(value, str) else ""

def _field(item: dict | object, key: str) -> any:
    if isinstance(item, dict):
        return item.get(key)
    return getattr(item, key, None)

def normalize_pilot_case_elements(
    items: Iterable[dict] | None, locale: str | None = "zh-CN",
) -> list[dict[str, str]] | None:
    """校验并规范化五要素作答。

    - 必须有且仅有 5 条、key 恰为上述 5 个且不重复
    - 每项 answer strip 后长度 2..2000
    - 成功返回规范顺序的 [{key, label, answer}]
    - 失败抛 ValueError（中文消息）
    """
    if items is None:
        return None
    item_list = list(items)
    if len(item_list) != len(CASE_ELEMENT_KEYS):
        raise ValueError("五要素必须包含：真实工况、选型依据、量化输入、验证对照、失效风险")

    labels = case_labels(locale)
    by_key: dict[str, dict[str, str]] = {}
    for item in item_list:
        key = _clean(_field(item, "key"))
        answer = _clean(_field(item, "answer"))
        if key not in CASE_ELEMENT_KEYS:
            raise ValueError("五要素必须包含：真实工况、选型依据、量化输入、验证对照、失效风险")
        if key in by_key:
            raise ValueError("五要素必须包含：真实工况、选型依据、量化输入、验证对照、失效风险")
        if not (_MIN_ANSWER_LEN <= len(answer) <= _MAX_ANSWER_LEN):
            raise ValueError("五要素作答过短")
        by_key[key] = {"key": key, "label": labels[key], "answer": answer}

    if set(by_key.keys()) != set(CASE_ELEMENT_KEYS):
        raise ValueError("五要素必须包含：真实工况、选型依据、量化输入、验证对照、失效风险")

    return [by_key[key] for key in CASE_ELEMENT_KEYS]

def pilot_case_block(items: Sequence[dict[str, str]], locale: str | None = "zh-CN") -> str:
    """生成追加到评估文本后的纯文本块（中文标签、编号 1-5）。"""
    if not items:
        return ""
    labels = case_labels(locale)
    lines = ["【阶段 4 五要素清单】"]
    for index, item in enumerate(items, 1):
        key = item.get("key", "")
        label = labels.get(key, key)
        answer = item.get("answer", "")
        lines.append(f"{index}. {label}：{answer}")
    return "\n".join(lines)
