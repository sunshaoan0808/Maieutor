"""统一 source_ref 规范化与校验服务

提供纯函数 normalize_source_ref，用于将原始 source_ref 规范化为统一格式：
{
    "v": 1,
    "material_id": 12,
    "chapter_id": 34,
    "page": 56,
    "paragraph": 2,
    "quote": "原文片段",
    "timestamp": null,
    "card_id": null
}

所有键可选/可为 null；未知键丢弃；类型校验失败时返回 None。
"""
from typing import Any, Optional


# 允许的键集合
ALLOWED_KEYS = {
    "v", "material_id", "chapter_id", "page", "paragraph",
    "quote", "timestamp", "card_id"
}

# 必须为正整数的键
POSITIVE_INT_KEYS = {"material_id", "chapter_id", "page", "paragraph", "card_id"}

# quote 最大长度
MAX_QUOTE_LENGTH = 500

# timestamp 最大长度
MAX_TIMESTAMP_LENGTH = 64


def _is_positive_int(value: Any) -> bool:
    """检查值是否为正整数"""
    return isinstance(value, int) and value > 0


def _is_string_within_length(value: Any, max_len: int) -> bool:
    """检查值是否为字符串且长度在限制内"""
    return isinstance(value, str) and len(value) <= max_len


def normalize_source_ref(raw: Any) -> Optional[dict]:
    """
    规范化 source_ref 为统一格式。

    Args:
        raw: 原始输入，应为 dict

    Returns:
        规范化后的 dict，或 None（输入非法、非 dict、或全部关键字段缺失/为空）
    """
    # 非 dict 直接返回 None
    if not isinstance(raw, dict):
        return None

    # 过滤仅保留允许的键
    filtered = {k: v for k, v in raw.items() if k in ALLOWED_KEYS}

    # 检查是否所有关键字段都缺失/为空
    key_fields = {"material_id", "chapter_id", "page", "quote", "card_id"}
    has_any_key_field = any(
        filtered.get(k) not in (None, "", []) for k in key_fields
    )
    if not has_any_key_field:
        return None

    # 规范化各字段
    result = {"v": 1}

    # 处理正整数字段
    for key in POSITIVE_INT_KEYS:
        val = filtered.get(key)
        if _is_positive_int(val):
            result[key] = val
        elif val is not None:
            # 类型不对，丢弃该键（不放入 result）
            pass

    # 处理 quote：字符串，截断到 500 字
    quote_val = filtered.get("quote")
    if _is_string_within_length(quote_val, MAX_QUOTE_LENGTH):
        result["quote"] = quote_val
    elif isinstance(quote_val, str) and len(quote_val) > MAX_QUOTE_LENGTH:
        result["quote"] = quote_val[:MAX_QUOTE_LENGTH]
    elif quote_val is not None:
        # 非字符串类型，丢弃
        pass

    # 处理 timestamp：字符串，最长 64
    ts_val = filtered.get("timestamp")
    if _is_string_within_length(ts_val, MAX_TIMESTAMP_LENGTH):
        result["timestamp"] = ts_val
    elif isinstance(ts_val, str) and len(ts_val) > MAX_TIMESTAMP_LENGTH:
        result["timestamp"] = ts_val[:MAX_TIMESTAMP_LENGTH]
    elif ts_val is not None:
        # 非字符串类型，丢弃
        pass

    # 如果只剩下 v=1，视为无效
    if len(result) == 1:
        return None

    return result


def is_source_ref_empty(source_ref: Optional[dict]) -> bool:
    """
    判断 source_ref 是否为"空"（None、{}、或仅含 v=1）
    """
    if source_ref is None:
        return True
    if not isinstance(source_ref, dict):
        return True
    if len(source_ref) == 0:
        return True
    if len(source_ref) == 1 and source_ref.get("v") == 1:
        return True
    return False
