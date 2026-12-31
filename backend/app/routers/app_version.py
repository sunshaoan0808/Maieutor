"""公开的 App 壳版本接口。"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app import __version__
from app.utils.paths import get_project_root

router = APIRouter()

MIN_SUPPORTED_VERSION_CODE = 0
_MANIFEST_RELATIVE_PATH = Path("release-manifest/latest.json")
_SEMVER_PATTERN = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


class AppVersionOut(BaseModel):
    platform: Literal["android"]
    version: str
    version_code: int
    min_supported_version_code: int
    download_url: str | None = None
    notes: str = ""
    published_at: str | None = None


def manifest_path() -> Path:
    """发布清单路径；容器里用 MNEMOX_RELEASE_MANIFEST 显式指定（仓库根 ≠ 镜像根）。"""
    override = os.environ.get("MNEMOX_RELEASE_MANIFEST", "").strip()
    if override:
        return Path(override).expanduser()
    return get_project_root() / _MANIFEST_RELATIVE_PATH


def load_manifest() -> dict:
    try:
        data = json.loads(manifest_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def version_code_for(version: str) -> int:
    match = _SEMVER_PATTERN.fullmatch(version.strip())
    if not match:
        return 0
    major, minor, patch = (int(part) for part in match.groups())
    return major * 10000 + minor * 100 + patch


@router.get("/version", response_model=AppVersionOut)
async def app_version(
    platform: Literal["android"] = Query(default="android"),
) -> AppVersionOut:
    manifest = load_manifest()
    version = str(manifest.get("latest_version") or __version__)

    downloads = manifest.get("downloads")
    download_url = downloads.get("android") if isinstance(downloads, dict) else None
    if not download_url:
        download_url = manifest.get("release_page")

    published_at = manifest.get("published_at")
    return AppVersionOut(
        platform=platform,
        version=version,
        version_code=version_code_for(version),
        min_supported_version_code=MIN_SUPPORTED_VERSION_CODE,
        download_url=str(download_url) if download_url else None,
        notes=str(manifest.get("release_notes") or ""),
        published_at=str(published_at) if published_at else None,
    )
