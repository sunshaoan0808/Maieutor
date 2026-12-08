"""CI may skip unrelated changes, but every collected backend case has one shard."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

SPEC = importlib.util.spec_from_file_location(
    "maieutor_ci_backend_tests",
    Path(__file__).resolve().parents[2] / "scripts/ci_backend_tests.py",
)
CI = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CI)


def test_frontend_and_document_changes_do_not_run_backend_full_suite():
    assert not CI.backend_needed(["frontend/src/ui/Button.tsx", "docs/example.md"], "pull_request")
    assert not CI.backend_needed(["frontend/src/features/coach/coach.module.css"], "push")


@pytest.mark.parametrize("path", [
    "backend/app/routers/chat.py", "backend/requirements-dev.lock",
    "backend/alembic/versions/new.py", "scripts/ci_backend_tests.py",
    ".github/workflows/ci.yml", "docker-compose.yml", ".env.example",
    "integrations/chatgpt/README.md", "pyproject.toml",
])
def test_backend_shared_and_ci_changes_always_run_backend(path):
    assert CI.backend_needed([path], "pull_request")


def test_manual_or_unknown_event_fails_safe_to_full_suite():
    assert CI.backend_needed([], "workflow_dispatch")
    assert CI.backend_needed(["README.md"], "workflow_call")


def test_shards_cover_every_case_once_and_keep_file_fixtures_together():
    items = [
        SimpleNamespace(nodeid=f"tests/test_case_{file}.py::test_case[{case}]")
        for file in range(100) for case in range(4)
    ]
    groups = []
    for shard in range(4):
        selected = list(items)
        CI.TestShard(shard, 4).pytest_collection_modifyitems(
            SimpleNamespace(hook=SimpleNamespace(pytest_deselected=Mock())), selected,
        )
        groups.append({item.nodeid for item in selected})
    assert set.union(*groups) == {item.nodeid for item in items}
    assert sum(map(len, groups)) == len(items)
    for file in range(100):
        owners = {CI.shard_for_node(f"tests/test_case_{file}.py::test_case[{case}]", 4) for case in range(4)}
        assert len(owners) == 1


def test_invalid_shard_configuration_is_rejected():
    with pytest.raises(ValueError):
        CI.TestShard(4, 4)
    with pytest.raises(ValueError):
        CI.shard_for_node("tests/test_case.py::test_case", 0)
