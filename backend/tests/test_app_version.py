"""公开 App 壳版本接口的回归测试。"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import __version__
from app.routers import app_version


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(app_version.router, prefix="/api/app")
    return TestClient(app)


def _write_manifest(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_android_version_returns_release_manifest(monkeypatch, tmp_path):
    path = tmp_path / "latest.json"
    _write_manifest(
        path,
        {
            "latest_version": "2.8.0",
            "release_notes": "阅读器：原件模式阅读后自动续读页码",
            "release_page": "https://example.com/releases/tag/v2.8.0",
            "published_at": "2026-12-12T16:10:33+08:00",
            "downloads": {"android": "https://example.com/android-2.8.0.apk"},
        },
    )
    monkeypatch.setattr(app_version, "manifest_path", lambda: path)

    response = _client().get("/api/app/version", params={"platform": "android"})

    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "android"
    assert body["version"] == "2.8.0"
    assert body["version_code"] == 20800
    assert body["min_supported_version_code"] == 0
    assert body["download_url"] == "https://example.com/android-2.8.0.apk"
    assert body["notes"] == "阅读器：原件模式阅读后自动续读页码"
    assert body["published_at"] == "2026-12-12T16:10:33+08:00"


def test_release_page_is_download_fallback(monkeypatch, tmp_path):
    path = tmp_path / "latest.json"
    _write_manifest(
        path,
        {
            "latest_version": "2.8.0",
            "release_page": "https://example.com/releases/tag/v2.8.0",
            "downloads": {"windows": "https://example.com/windows.exe"},
        },
    )
    monkeypatch.setattr(app_version, "manifest_path", lambda: path)

    body = _client().get("/api/app/version").json()

    assert body["download_url"] == "https://example.com/releases/tag/v2.8.0"


def test_unknown_platform_is_rejected(monkeypatch, tmp_path):
    path = tmp_path / "latest.json"
    _write_manifest(path, {"latest_version": "2.8.0"})
    monkeypatch.setattr(app_version, "manifest_path", lambda: path)

    response = _client().get("/api/app/version", params={"platform": "ios"})

    assert response.status_code == 422


def test_missing_manifest_falls_back_without_error(monkeypatch, tmp_path):
    monkeypatch.setattr(app_version, "manifest_path", lambda: tmp_path / "missing.json")

    response = _client().get("/api/app/version")

    assert response.status_code == 200
    body = response.json()
    assert body["version"] == __version__
    assert body["version_code"] == app_version.version_code_for(__version__)
    assert body["download_url"] is None
    assert body["notes"] == ""
    assert body["published_at"] is None


def test_broken_manifest_falls_back_without_error(monkeypatch, tmp_path):
    path = tmp_path / "latest.json"
    path.write_text("{not valid json", encoding="utf-8")
    monkeypatch.setattr(app_version, "manifest_path", lambda: path)

    response = _client().get("/api/app/version")

    assert response.status_code == 200
    assert response.json()["version"] == __version__


def test_version_endpoint_is_public_and_registered():
    from app.main import app

    response = TestClient(app).get("/api/app/version")

    assert response.status_code == 200
    assert response.json()["platform"] == "android"


def test_non_semver_version_code_is_zero():
    assert app_version.version_code_for("2.8") == 0
    assert app_version.version_code_for("v2.8.0") == 0
