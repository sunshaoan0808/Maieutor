"""version_bump.py 从 git 提交生成发版文案的测试。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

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
    return _load("version_bump_release_notes_under_test", "scripts/version_bump.py")


def _install_fake_git(monkeypatch, module, subjects, *, fail=False, commit="deadbeef"):
    def fake_run(cmd, **_kwargs):
        args = cmd[1:]
        if fail:
            return SimpleNamespace(returncode=1, stdout="", stderr="fatal: no git")
        if args[:2] == ["rev-parse", "--verify"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="")
        if args[:3] == ["log", "-1", "--format=%H"]:
            return SimpleNamespace(returncode=0, stdout=f"{commit}\n", stderr="")
        if args[:3] == ["log", "--no-merges", "--pretty=%s"]:
            assert args[3] == f"{commit}..HEAD"
            return SimpleNamespace(returncode=0, stdout="\n".join(subjects) + "\n", stderr="")
        raise AssertionError(f"unexpected git args: {args}")

    monkeypatch.setattr(module.subprocess, "run", fake_run)


def test_filters_release_commit_and_keeps_three_subjects(monkeypatch, version_bump):
    _install_fake_git(
        monkeypatch,
        version_bump,
        [
            "chore(release): 2.8.0",
            "feat: 甲功能",
            "fix: 乙问题",
            "docs: 丙文档",
            "test: 丁测试",
        ],
    )

    notes = version_bump.release_notes_from_commits("2.8.0", "旧文案")

    assert notes == "feat: 甲功能；fix: 乙问题；docs: 丙文档"


def test_truncates_summary_to_120_characters(monkeypatch, version_bump):
    _install_fake_git(
        monkeypatch,
        version_bump,
        ["A" * 60, "B" * 60, "C" * 60],
    )

    notes = version_bump.release_notes_from_commits("2.8.0", "旧文案")

    assert len(notes) == 120
    assert notes.endswith("…")


def test_git_failure_falls_back_to_old_notes(monkeypatch, version_bump):
    _install_fake_git(monkeypatch, version_bump, [], fail=True)

    notes = version_bump.release_notes_from_commits("2.8.0", "旧文案")

    assert notes == "旧文案"


def test_only_release_commits_falls_back_to_old_notes(monkeypatch, version_bump):
    _install_fake_git(monkeypatch, version_bump, ["chore(release): 2.8.0"])

    notes = version_bump.release_notes_from_commits("2.8.0", "旧文案")

    assert notes == "旧文案"


def test_bump_writes_generated_notes_to_manifest(monkeypatch, tmp_path, version_bump):
    (tmp_path / "backend/app").mkdir(parents=True)
    (tmp_path / "release-manifest").mkdir()
    (tmp_path / "backend/app/__init__.py").write_text('__version__ = "2.8.0"\n', encoding="utf-8")
    (tmp_path / "backend/app/config.py").write_text('APP_VERSION: str = "2.8.0"\n', encoding="utf-8")
    (tmp_path / ".env.example").write_text("APP_VERSION=2.8.0\n", encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text("# 更新日志\n", encoding="utf-8")
    (tmp_path / "release-manifest/latest.json").write_text(
        json.dumps({"latest_version": "2.8.0", "release_notes": "旧文案"}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(version_bump, "ROOT", tmp_path)
    monkeypatch.setattr(
        version_bump,
        "release_notes_from_commits",
        lambda version, fallback: "feat: 新功能",
    )

    version_bump.bump("patch", None, "sunshaoan0808/Maieutor", False, notes_from_commits=True)

    manifest = json.loads((tmp_path / "release-manifest/latest.json").read_text(encoding="utf-8"))
    assert manifest["latest_version"] == "2.8.1"
    assert manifest["release_notes"] == "feat: 新功能"
