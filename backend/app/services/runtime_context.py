"""Model context projections, independent of durable checkpoints and traces."""
from __future__ import annotations

import json
from app.services.context_builder import estimate_tokens


def compact_observation(observation: dict, *, max_chars=2400) -> str:
    dump = lambda value: json.dumps(value, ensure_ascii=False, default=str)
    full = dump(observation)
    if len(full) <= max_chars:
        return full
    compact = {"truncated": True}
    # Preserve complete inference objects, including counters and scope.
    keys = sorted(observation, key=lambda key: (key != "personal_context", key != "items", key))
    for key in keys:
        value = observation[key]
        if isinstance(value, list):
            compact[key] = []
            for item in value:
                candidate = {**compact, key: compact[key] + [item]}
                if len(dump(candidate)) <= max_chars:
                    compact = candidate
        elif len(dump({**compact, key: value})) <= max_chars:
            compact[key] = value
    return dump(compact)


def project_messages(messages: list[dict[str, str]], *, token_budget: int):
    """Keep the goal and complete recent exchanges; never mutate the checkpoint."""
    if not messages:
        return [], {"omitted_messages": 0}
    cost = lambda msg: estimate_tokens(msg.get("content", "")) + 8
    selected = [dict(messages[0])]
    used = cost(messages[0])
    if used > token_budget:
        raise ValueError("model_context_budget")
    # Assistant decision + its user-role tool result is one atomic exchange.
    groups = []
    for msg in messages[1:]:
        if msg.get("role") == "assistant" or not groups:
            groups.append([])
        groups[-1].append(msg)
    tail = []
    for group in reversed(groups):
        group_cost = sum(cost(msg) for msg in group)
        if used + group_cost > token_budget:
            # If the latest observation cannot fit, don't pretend the model
            # has seen it or silently continue with only the original goal.
            if not tail:
                raise ValueError("model_context_budget")
            break
        used += group_cost
        tail = [dict(msg) for msg in group] + tail
    selected.extend(tail)
    return selected, {"omitted_messages": len(messages) - len(selected), "estimated_tokens": used}
