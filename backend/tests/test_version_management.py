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


def _seed_repo(root: Path, version: str = "2.9.2") -> Path:
    (root / "backend/app").mkdir(parents=True)
    (root / "release-manifest").mkdir()
    (root / "frontend").mkdir()
    (root / "desktop").mkdir()
    (root / "backend/app/__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    (root / "backend/app/config.py").write_text(f'APP_VERSION: str = "{version}"\n', encoding="utf-8")
    (root / ".env.example").write_text(f"APP_VERSION={version}\n", encoding="utf-8")
    (root / "CHANGELOG.md").write_text(
        "# 更新日志\n\n## [2.9.1] - 2026-12-11\n\n- 旧条目\n", encoding="utf-8"
    )
    for name in ("frontend", "desktop"):
        (root / name / "package.json").write_text(
            json.dumps({"name": f"maieutor-{name}", "version": version}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (root / name / "package-lock.json").write_text(
            json.dumps(
                {
                    "name": f"maieutor-{name}",
                    "version": version,
                    "lockfileVersion": 3,
                    "packages": {"": {"name": f"maieutor-{name}", "version": version}},
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    (root / "release-manifest/latest.json").write_text(
        json.dumps(
            {
                "latest_version": version,
                "release_notes": "旧文案",
                "release_page": f"https://github.com/sunshaoan0808/Maieutor/releases/tag/v{version}",
                "published_at": "2026-12-11T00:00:00+08:00",
                "downloads": {
                    "windows": f"https://github.com/sunshaoan0808/Maieutor/releases/download/v{version}/Maieutor-Setup-{version}.exe"
                },
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return root


def test_dry_run_is_zero_write(monkeypatch, tmp_path, version_bump):
    _seed_repo(tmp_path)
    monkeypatch.setattr(version_bump, "ROOT", tmp_path)
    init_path = tmp_path / "backend/app/__init__.py"
    changelog = tmp_path / "CHANGELOG.md"
    manifest = tmp_path / "release-manifest/latest.json"
    init_bytes = init_path.read_bytes()
    changelog_bytes = changelog.read_bytes()
    manifest_bytes = manifest.read_bytes()
    notes_before = sorted(tmp_path.glob("release-notes-*.md"))

    result = version_bump.bump("patch", None, "sunshaoan0808/Maieutor", True)

    assert result["dry_run"] is True
    assert result["old"] == "2.9.2"
    assert result["new"] == "2.9.3"
    paths = {entry["path"] for entry in result["files"]}
    assert "backend/app/__init__.py" in paths
    assert init_path.read_bytes() == init_bytes
    assert changelog.read_bytes() == changelog_bytes
    assert manifest.read_bytes() == manifest_bytes
    assert sorted(tmp_path.glob("release-notes-*.md")) == notes_before
    assert not (tmp_path / "release-notes-v2.9.3.md").exists()
    assert not (tmp_path / "release-notes").exists()


def test_dry_run_files_metadata(monkeypatch, tmp_path, version_bump):
    _seed_repo(tmp_path)
    monkeypatch.setattr(version_bump, "ROOT", tmp_path)

    result = version_bump.bump("patch", None, "sunshaoan0808/Maieutor", True)

    files = {entry["path"]: entry for entry in result["files"]}
    assert files["backend/app/__init__.py"]["action"] == "modify"
    assert files["backend/app/__init__.py"]["bytes_before"] > 0
    assert files["backend/app/__init__.py"]["bytes_after"] > 0
    assert files["release-notes-v2.9.3.md"]["action"] == "create"
    assert files["release-notes-v2.9.3.md"]["bytes_before"] == 0
    assert all(set(entry) == {"path", "action", "bytes_before", "bytes_after"} for entry in result["files"])


def test_real_bump_syncs_all_ten_locations(monkeypatch, tmp_path, version_bump):
    _seed_repo(tmp_path)
    monkeypatch.setattr(version_bump, "ROOT", tmp_path)

    returned = version_bump.bump("patch", "测试发布", "sunshaoan0808/Maieutor", False)

    assert returned == "2.9.3"
    versions = version_bump.collect()
    assert len(versions) == 10
    assert set(versions.values()) == {"2.9.3"}
    manifest = json.loads((tmp_path / "release-manifest/latest.json").read_text(encoding="utf-8"))
    assert manifest["latest_version"] == "2.9.3"
    notes = (tmp_path / "release-notes-v2.9.3.md").read_text(encoding="utf-8")
    assert "v2.9.3" in notes and "Maieutor-Setup-2.9.3.exe" in notes
    changelog = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [2.9.3]" in changelog and "测试发布" in changelog
