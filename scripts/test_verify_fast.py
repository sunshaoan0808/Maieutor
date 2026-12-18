#!/usr/bin/env python3
"""Tests for verify_fast.py"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Load verify_fast module
spec = importlib.util.spec_from_file_location('verify_fast', ROOT / 'scripts/verify_fast.py')
verify_fast = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify_fast)


class TestVerifyFast:
    """Tests for verify_fast.py functionality."""

    def test_validate_paths_valid(self):
        """Test that valid relative paths pass validation."""
        paths = ["backend/app/routers/anki.py", "frontend/src/components/Foo.tsx"]
        validated = verify_fast.validate_paths(paths, ROOT)
        assert len(validated) == 2
        assert validated[0] == Path("backend/app/routers/anki.py")
        assert validated[1] == Path("frontend/src/components/Foo.tsx")

    def test_validate_paths_rejects_absolute(self):
        """Test that absolute paths are rejected."""
        paths = ["/root/Maieutor/backend/app/routers/anki.py"]
        with pytest.raises(ValueError, match="Absolute paths not allowed"):
            verify_fast.validate_paths(paths, ROOT)

    def test_validate_paths_rejects_traversal(self):
        """Test that path traversal is rejected."""
        paths = ["backend/app/../routers/anki.py"]
        with pytest.raises(ValueError, match="Path traversal not allowed"):
            verify_fast.validate_paths(paths, ROOT)

    def test_validate_paths_rejects_outside_repo(self):
        """Test that paths outside repo are rejected."""
        # Use a path that would escape the repo - this is caught by path traversal check first
        paths = ["../../etc/passwd"]
        with pytest.raises(ValueError, match="Path traversal not allowed"):
            verify_fast.validate_paths(paths, ROOT)

    def test_select_backend_tests_no_changes(self):
        """Test that with no changes, only guard tests are selected."""
        # Create a mock test file list
        test_files = [
            ROOT / "backend/tests/test_api_contract_boundary.py",
            ROOT / "backend/tests/test_transaction_ownership_architecture.py",
            ROOT / "backend/tests/test_api_datetime_contract.py",
            ROOT / "backend/tests/test_utc_contract.py",
            ROOT / "backend/tests/test_anki.py",
            ROOT / "backend/tests/test_teaching_pack.py",
        ]

        with patch.object(verify_fast, 'find_backend_test_files', return_value=test_files):
            # Mock Path.exists for guard tests
            with patch('pathlib.Path.exists', return_value=True):
                selected, warnings = verify_fast.select_backend_tests(set(), test_files)

        # Should only have guard tests
        guard_names = {t.name for t in selected}
        assert "test_api_contract_boundary.py" in guard_names
        assert "test_transaction_ownership_architecture.py" in guard_names
        assert "test_api_datetime_contract.py" in guard_names
        assert "test_utc_contract.py" in guard_names
        # Should not have other tests
        assert "test_anki.py" not in guard_names
        assert "test_teaching_pack.py" not in guard_names
        assert len(warnings) == 0

    def test_select_backend_tests_anki_router(self):
        """Test that anki router change selects anki tests."""
        test_files = [
            ROOT / "backend/tests/test_api_contract_boundary.py",
            ROOT / "backend/tests/test_anki.py",
            ROOT / "backend/tests/test_anki_cards.py",
            ROOT / "backend/tests/test_other.py",
        ]

        changes = {Path("backend/app/routers/anki.py")}

        with patch.object(verify_fast, 'find_backend_test_files', return_value=test_files):
            with patch('pathlib.Path.exists', return_value=True):
                selected, warnings = verify_fast.select_backend_tests(changes, test_files)

        selected_names = {t.name for t in selected}
        # Guard tests + anki tests
        assert "test_api_contract_boundary.py" in selected_names
        assert "test_anki.py" in selected_names
        assert "test_anki_cards.py" in selected_names
        assert "test_other.py" not in selected_names
        assert len(warnings) == 0

    def test_select_backend_tests_teaching_pack_service(self):
        """Test that teaching_pack_service.py change selects teaching_pack tests."""
        test_files = [
            ROOT / "backend/tests/test_api_contract_boundary.py",
            ROOT / "backend/tests/test_teaching_pack.py",
            ROOT / "backend/tests/test_teaching_pack_service.py",
            ROOT / "backend/tests/test_other.py",
        ]

        changes = {Path("backend/app/services/teaching_pack_service.py")}

        with patch.object(verify_fast, 'find_backend_test_files', return_value=test_files):
            with patch('pathlib.Path.exists', return_value=True):
                selected, warnings = verify_fast.select_backend_tests(changes, test_files)

        selected_names = {t.name for t in selected}
        assert "test_api_contract_boundary.py" in selected_names
        assert "test_teaching_pack.py" in selected_names
        assert "test_teaching_pack_service.py" in selected_names
        assert "test_other.py" not in selected_names
        assert len(warnings) == 0

    def test_select_backend_tests_no_match_warning(self):
        """Test that unmatched module produces warning."""
        test_files = [
            ROOT / "backend/tests/test_api_contract_boundary.py",
            ROOT / "backend/tests/test_other.py",
        ]

        changes = {Path("backend/app/services/unknown_service.py")}

        with patch.object(verify_fast, 'find_backend_test_files', return_value=test_files):
            with patch('pathlib.Path.exists', return_value=True):
                selected, warnings = verify_fast.select_backend_tests(changes, test_files)

        selected_names = {t.name for t in selected}
        assert "test_api_contract_boundary.py" in selected_names
        assert "test_other.py" not in selected_names
        assert len(warnings) == 1
        assert "No test match for app/services/unknown_service.py" in warnings[0]

    def test_select_backend_tests_alembic_version(self):
        """Test that alembic version change adds version management test and warning."""
        test_files = [
            ROOT / "backend/tests/test_api_contract_boundary.py",
            ROOT / "backend/tests/test_version_management.py",
        ]

        changes = {Path("backend/alembic/versions/abc123_add_column.py")}

        with patch.object(verify_fast, 'find_backend_test_files', return_value=test_files):
            with patch('pathlib.Path.exists', return_value=True):
                selected, warnings = verify_fast.select_backend_tests(changes, test_files)

        selected_names = {t.name for t in selected}
        assert "test_api_contract_boundary.py" in selected_names
        assert "test_version_management.py" in selected_names
        assert len(warnings) == 1
        assert "manual review of migration chain required" in warnings[0]

    def test_select_backend_tests_test_file_itself(self):
        """Test that changing a test file includes that test."""
        test_files = [
            ROOT / "backend/tests/test_api_contract_boundary.py",
            ROOT / "backend/tests/test_custom.py",
        ]

        changes = {Path("backend/tests/test_custom.py")}

        with patch.object(verify_fast, 'find_backend_test_files', return_value=test_files):
            with patch('pathlib.Path.exists', return_value=True):
                selected, warnings = verify_fast.select_backend_tests(changes, test_files)

        selected_names = {t.name for t in selected}
        assert "test_api_contract_boundary.py" in selected_names
        assert "test_custom.py" in selected_names
        assert len(warnings) == 0

    def test_select_backend_tests_excludes_lesson_tutor(self):
        """Test that test_lesson_tutor.py is excluded even if matched."""
        test_files = [
            ROOT / "backend/tests/test_api_contract_boundary.py",
            ROOT / "backend/tests/test_lesson_tutor.py",
            ROOT / "backend/tests/test_lesson_tutor_ai.py",
        ]

        changes = {Path("backend/app/services/lesson_tutor_ai.py")}

        with patch.object(verify_fast, 'find_backend_test_files', return_value=test_files):
            with patch('pathlib.Path.exists', return_value=True):
                selected, warnings = verify_fast.select_backend_tests(changes, test_files)

        selected_names = {t.name for t in selected}
        assert "test_api_contract_boundary.py" in selected_names
        assert "test_lesson_tutor_ai.py" in selected_names
        assert "test_lesson_tutor.py" not in selected_names  # Excluded!

    def test_should_run_frontend_default(self):
        """Test frontend detection with frontend/src/ changes."""
        changes = {Path("frontend/src/components/Foo.tsx")}
        args = MagicMock(no_frontend=False, frontend=False)
        assert verify_fast.should_run_frontend(changes, args) is True

    def test_should_run_frontend_no_frontend_flag(self):
        """Test --no-frontend disables frontend check."""
        changes = {Path("frontend/src/components/Foo.tsx")}
        args = MagicMock(no_frontend=True, frontend=False)
        assert verify_fast.should_run_frontend(changes, args) is False

    def test_should_run_frontend_frontend_flag(self):
        """Test --frontend forces frontend check."""
        changes = {Path("backend/app/routers/anki.py")}
        args = MagicMock(no_frontend=False, frontend=True)
        assert verify_fast.should_run_frontend(changes, args) is True

    def test_should_run_frontend_no_src_change(self):
        """Test frontend not run for non-src frontend changes."""
        changes = {Path("frontend/package.json")}
        args = MagicMock(no_frontend=False, frontend=False)
        assert verify_fast.should_run_frontend(changes, args) is False

    def test_match_test_for_module_service_suffix(self):
        """Test that _service suffix is stripped for matching."""
        test_files = [
            ROOT / "backend/tests/test_teaching_pack.py",
            ROOT / "backend/tests/test_other.py",
        ]

        module_path = Path("backend/app/services/teaching_pack_service.py")
        matched = verify_fast.match_test_for_module(module_path, test_files)

        assert len(matched) == 1
        assert matched[0].name == "test_teaching_pack.py"

    def test_match_test_for_module_router(self):
        """Test router module matching."""
        test_files = [
            ROOT / "backend/tests/test_anki.py",
            ROOT / "backend/tests/test_other.py",
        ]

        module_path = Path("backend/app/routers/anki.py")
        matched = verify_fast.match_test_for_module(module_path, test_files)

        assert len(matched) == 1
        assert matched[0].name == "test_anki.py"

    def test_match_test_for_module_plural_router(self):
        """Plural routers should still find singular test filenames."""
        test_files = [
            ROOT / "backend/tests/test_teaching_pack.py",
            ROOT / "backend/tests/test_other.py",
        ]
        module_path = Path("backend/app/routers/teaching_packs.py")
        matched = verify_fast.match_test_for_module(module_path, test_files)
        assert [item.name for item in matched] == ["test_teaching_pack.py"]


class TestVerifyFastIntegration:
    """Integration tests using dry-run."""

    def test_dry_run_backend_only(self):
        """Test dry-run with backend path."""
        # Use subprocess to run the actual script
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/verify_fast.py"),
             "--dry-run", "--paths", "backend/app/routers/anki.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0
        assert "DRY RUN" in result.stdout
        assert "Backend:" in result.stdout
        assert "test_anki" in result.stdout or "anki" in result.stdout.lower()

    def test_dry_run_frontend_disabled(self):
        """Test dry-run with frontend path but --no-frontend."""
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/verify_fast.py"),
             "--dry-run", "--paths", "frontend/src/foo.tsx", "--no-frontend"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0
        assert "DRY RUN" in result.stdout
        assert "Frontend: (disabled)" in result.stdout

    def test_dry_run_frontend_enabled(self):
        """Test dry-run with frontend path and --frontend."""
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/verify_fast.py"),
             "--dry-run", "--paths", "frontend/src/foo.tsx", "--frontend"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0
        assert "DRY RUN" in result.stdout
        assert "Frontend:" in result.stdout
        assert "tsc --noEmit" in result.stdout


# Import subprocess at module level for integration tests
import subprocess

if __name__ == "__main__":
    pytest.main([__file__, "-v"])