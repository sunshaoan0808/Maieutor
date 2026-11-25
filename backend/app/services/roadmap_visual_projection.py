"""Read-only Stage C projection: visual states are derived, never stored as mastery facts."""
from __future__ import annotations

import copy
from typing import Any


def project_node_visual(node: dict[str, Any]) -> dict[str, str | bool]:
    """Three independent layers, with no guessed retention probability."""
    status = node.get("status")
    if status == "mastered":
        phase, mastery = "studied", "consolidated"
    elif status == "needs_validation":
        phase, mastery = "practiced", "needs_validation"
    elif status == "learning":
        phase, mastery = "learning", "unverified"
    elif status == "not_started":
        phase, mastery = "not_started", "unverified"
    else:
        phase, mastery = "needs_diagnosis", "unverified"

    # The original verified status is intentionally retained even when due.
    due = bool(node.get("review_due"))
    return {
        "study_phase": phase,
        "mastery_tier": mastery,
        "review_freshness": "due" if due else "not_due_or_unknown",
        "has_due_review": due,
        "source": "existing_task_and_evidence_projection",
    }


def with_node_visuals(roadmap: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(roadmap)
    for stage in result.get("stages", []):
        for node in stage.get("nodes", []):
            node["visual"] = project_node_visual(node)
    return result
