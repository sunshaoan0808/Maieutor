"""Stage C visual state only reflects underlying evidence and review schedule."""
from app.services.roadmap_visual_projection import with_node_visuals, project_node_visual


def test_review_due_never_erases_prior_consolidated_mastery():
    node = {"key": "a", "status": "mastered", "review_due": True,
            "evidence_counts": {"direct": 2}, "task_count": 1}
    snapshot = {"stages": [{"nodes": [node]}]}
    result = with_node_visuals(snapshot)
    projection = result["stages"][0]["nodes"][0]["visual"]
    assert projection["mastery_tier"] == "consolidated"
    assert projection["review_freshness"] == "due"
    assert projection["has_due_review"]
    assert result["stages"][0]["nodes"][0]["status"] == "mastered"
    assert "visual" not in node


def test_learning_and_unverified_status_are_conservative():
    assert project_node_visual({"status": "needs_validation", "review_due": False})["mastery_tier"] == "needs_validation"
    assert project_node_visual({"status": "learning", "review_due": False})["mastery_tier"] == "unverified"
    assert project_node_visual({"status": "needs_diagnosis"})["study_phase"] == "needs_diagnosis"
