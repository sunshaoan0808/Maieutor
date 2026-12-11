"""版本号一致性守卫：任何位置漏改都应该在 CI 里红掉。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def version_bump():
    return _load("version_bump_under_test", "scripts/version_bump.py")


def test_all_version_locations_consistent(version_bump):
    versions = version_bump.collect()
    baseline = versions["backend_package"]
    mismatches = {name: value for name, value in versions.items() if value != baseline}
    assert not mismatches, f"版本号不一致，统一改成 {baseline}: {mismatches}"


def test_version_is_semver(version_bump):
    assert version_bump.SEMVER.fullmatch(version_bump.current_version())


def test_manifest_points_at_fork_and_matches_version(version_bump):
    version = version_bump.current_version()
    manifest = json.loads((ROOT / "release-manifest/latest.json").read_text(encoding="utf-8"))
    assert manifest["latest_version"] == version
    assert version_bump.DEFAULT_REPO in manifest["release_page"]
    assert f"/tag/v{version}" in manifest["release_page"]
    assert f"Maieutor-Setup-{version}.exe" in manifest["downloads"]["windows"]


def test_release_notes_exist_for_current_version(version_bump):
    version = version_bump.current_version()
    notes = ROOT / f"release-notes-v{version}.md"
    assert notes.is_file(), f"缺少 {notes.name}"
    text = notes.read_text(encoding="utf-8")
    assert f"v{version}" in text
    assert f"Maieutor-Setup-{version}.exe" in text


def test_backend_settings_and_package_version_match():
    from app import __version__
    from app.config import settings

    assert settings.APP_VERSION == __version__
