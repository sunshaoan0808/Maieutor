"""Translate generated metadata without editing the learner's own source prose."""
_ENUMS = {"candidate": "待核对", "reference_only": "仅供回顾",
          "sql_record": "学习记录", "sql_baseline": "学习记录"}
_METADATA_KEYS = {"status", "review_status", "applicability", "retrieved_by", "match_kind",
                  "epistemic_type", "retention_mode", "display_status", "validation_level", "support_level", "usage", "mode"}
_SERVER_ONLY_KEYS = frozenset({
    "backend", "prompt_version", "policy_version", "decision_version", "criterion_version",
    "hint_exposure", "selection", "teaching_move", "optional_counterexample",
})


def learner_context_view(value, *, metadata_key=None):
    if isinstance(value, dict):
        return {("仅供回顾" if key == "reference_only" else key):
                    learner_context_view(item, metadata_key=key)
                for key, item in value.items() if key not in _SERVER_ONLY_KEYS}
    if isinstance(value, list):
        return [learner_context_view(item, metadata_key=metadata_key) for item in value]
    if isinstance(value, str) and metadata_key in _METADATA_KEYS:
        return _ENUMS.get(value, value)
    return value
