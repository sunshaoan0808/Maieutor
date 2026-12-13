"""CLI 契约测试：enhance_figure_assets.py 的锁、restore chmod、manifest 写入行为。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image
import numpy as np

def _make_text_figure(path: Path):
    """生成一张带灰边的文字配图（灰度，白底黑笔画+灰边），模拟真实脏图。"""
    width, height = 160, 200
    arr = np.full((height, width), 252, dtype=np.uint8)
    for y in range(20, height - 20, 18):
        arr[y:y + 3, 20:width - 20] = 40
    for x in range(30, width - 30, 22):
        arr[20:height - 20, x:x + 3] = 40
    halo = (arr > 100) & (arr < 250)
    near_ink = np.zeros_like(halo)
    ink = arr < 100
    for dy in (-2, -1, 1, 2):
        for dx in (-2, -1, 1, 2):
            near_ink |= np.roll(np.roll(ink, dy, axis=0), dx, axis=1)
    arr[near_ink & ~ink] = 200
    img = Image.fromarray(arr, mode="L")
    img.save(path)

def _run_cli(tmp_path: Path, *args: str, env=None) -> tuple[int, str, str]:
    """在 tmp_path 下跑脚本，返回 (rc, stdout, stderr)。"""
    script = Path(__file__).resolve().parents[1] / "scripts" / "enhance_figure_assets.py"
    cmd = [sys.executable, str(script), "--root", str(tmp_path / "material_assets"), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=env)
    return proc.returncode, proc.stdout, proc.stderr

def test_second_instance_exits_with_code_2(tmp_path):
    """第二个实例拿到 exit code 2（锁冲突）。"""
    assets = tmp_path / "material_assets" / "7" / "pdf_images"
    assets.mkdir(parents=True)
    _make_text_figure(assets / "p3_img1.png")

    # 先跑一个干运行拿锁并保持（用一个长时间 sleep 模拟，这里用 dry-run 快速结束再起第二个）
    # 更稳健的做法：直接在测试里把锁文件创建好并持有 fd
    import scripts.enhance_figure_assets as script_mod
    lock_path = script_mod.lock_path_for((tmp_path / "material_assets").resolve())
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = lock_path.open("w")
    import fcntl
    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    lock_fd.write("99999")
    lock_fd.flush()

    try:
        rc, out, err = _run_cli(tmp_path, "--dry-run")
        assert rc == 2, f"rc={rc}, out={out}, err={err}"
        assert "another instance is running" in out
        assert "pid=99999" in out
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        lock_fd.close()

def test_restore_calls_os_chmod_0o644(tmp_path, monkeypatch):
    """restore 路径会调用 os.chmod(dst, 0o644)。"""
    # 直接测试 restore_all 函数，避免 subprocess 隔离导致 monkeypatch 失效
    assets = tmp_path / "material_assets" / "7" / "pdf_images"
    assets.mkdir(parents=True)
    backup_root = tmp_path / "material_asset_backups" / "7"
    backup_root.mkdir(parents=True)
    _make_text_figure(assets / "p3_img1.png")
    # 造备份（原图）
    import shutil
    shutil.copy2(assets / "p3_img1.png", backup_root / "p3_img1.png")
    # 修改现图（模拟已增强过的版本：尺寸变大），这样 restore 才会还原
    Image.new("L", (320, 400), 200).save(assets / "p3_img1.png")

    chmod_calls = []

    def mock_chmod(path, mode, *args, **kwargs):
        chmod_calls.append((str(path), mode))

    # Patch os.chmod in the script module
    import scripts.enhance_figure_assets as script_mod
    monkeypatch.setattr(script_mod.os, "chmod", mock_chmod)

    n = script_mod.restore_all(tmp_path / "material_assets", None, None)
    assert n == 1
    assert any(mode == 0o644 for _, mode in chmod_calls), f"chmod calls: {chmod_calls}"

def test_manifest_only_contains_applied_keys(tmp_path):
    """manifest 只写 applied 的 key，不写 skipped_*。"""
    assets = tmp_path / "material_assets" / "7" / "pdf_images"
    assets.mkdir(parents=True)
    # 一张会被处理的文字图（带灰边，会被清洗）
    _make_text_figure(assets / "p3_img1.png")
    # 一张彩色图（默认跳过，产生 skipped_other）
    Image.new("RGB", (40, 40), (200, 40, 40)).save(assets / "p3_img2.png")
    # 一张干净的文字图（无灰边，会被跳过，产生 skipped_other）
    clean_img = Image.new("L", (160, 200), 255)
    for y in range(50, 150):
        for x in range(50, 110):
            clean_img.putpixel((x, y), 30)
    clean_img.save(assets / "p3_img3.png")

    rc, out, err = _run_cli(tmp_path)
    assert rc == 0, f"rc={rc}, out={out}, err={err}"

    manifest_path = tmp_path / "material_assets" / "enhance_manifest.json"
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text())
    # 只有 p3_img1 被 applied（p3_img2 是彩色跳过，p3_img3 干净跳过）
    assert list(manifest.keys()) == ["7/p3_img1.png"]
    assert manifest["7/p3_img1.png"]["kind"] == "text"

def test_dry_run_does_not_modify_files(tmp_path):
    """dry-run 不得改动任何文件；前后 git status --porcelain 的图片路径集合必须不变。"""
    assets = tmp_path / "material_assets" / "7" / "pdf_images"
    assets.mkdir(parents=True)
    _make_text_figure(assets / "p3_img1.png")
    Image.new("RGB", (40, 40), (200, 40, 40)).save(assets / "p3_img2.png")

    before = {str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file()}

    rc, out, err = _run_cli(tmp_path, "--dry-run")
    assert rc == 0

    after = {str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file()}
    assert before == after, f"文件集合变化: {after - before}"
    # 备份目录也不该被创建
    backup_root = tmp_path / "material_asset_backups"
    assert not backup_root.exists(), "dry-run 不应创建备份目录"


def test_manifest_preserves_history_of_other_materials(tmp_path):
    """跑单个 material 不得清掉其它 material 的历史 manifest 记录（回归：旧实现按 applied_keys 重建）。"""
    assets = tmp_path / "material_assets" / "7" / "pdf_images"
    assets.mkdir(parents=True)
    _make_text_figure(assets / "p3_img1.png")
    manifest_path = tmp_path / "material_assets" / "enhance_manifest.json"
    manifest_path.write_text(json.dumps({"9/p1_img1.png": {"kind": "text"}}), "utf-8")

    rc, out, err = _run_cli(tmp_path)
    assert rc == 0, f"rc={rc}, out={out}, err={err}"
    got = json.loads(manifest_path.read_text())
    assert "9/p1_img1.png" in got, f"历史记录被清掉: {got}"
    assert "7/p3_img1.png" in got, f"本次结果没写进去: {got}"
