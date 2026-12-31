"""批量清洗 PDF 配图资产（NLM + 软 levels，无模型）。

用法（容器内或宿主 venv 均可）::

    python -m scripts.enhance_figure_assets --dry-run
    python -m scripts.enhance_figure_assets --material 9 --only p80_img1
    python -m scripts.enhance_figure_assets --material 9
    python -m scripts.enhance_figure_assets --restore --material 9
    # 容器内还原建议指定 uid，避免挂载卷 PermissionError：
    docker exec -u 10001 -w /app ... python -m scripts.enhance_figure_assets --restore --material 9

原图备份到 ``<material_assets 同级>/material_asset_backups/<id>/``，只备份一次；
``--restore`` 用它还原，还原后自动清掉备份。彩色图默认跳过，加 ``--include-color``
才做"只抬白场不改色相"的轻度处理。
已经清洗过的图（备份已存在）默认跳过，重复执行幂等。
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image

if __package__ in (None, ""):  # 允许 python scripts/enhance_figure_assets.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.figure_enhance import (  # noqa: E402
    classify_figure,
    enhance_color_figure,
    enhance_figure,
)

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}
BACKUP_ROOT_NAME = "material_asset_backups"
MANIFEST = "enhance_manifest.json"

def lock_path_for(materials_dir: Path) -> Path:
    """锁文件放临时目录：同一 material_assets 映射到同一把锁，且不往数据区写任何东西。"""
    digest = hashlib.sha1(str(materials_dir).encode("utf-8")).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / f"maieutor-enhance-{digest}.lock"


def backup_dir_for(materials_dir: Path, material_dir: Path) -> Path:
    """备份放在 material_assets 之外，避免被配图接口按文件名兜底命中。"""
    return materials_dir.parent / BACKUP_ROOT_NAME / material_dir.name

def iter_assets(materials_dir: Path, material: int | None, only: str | None):
    for material_dir in sorted(materials_dir.iterdir()):
        if not material_dir.is_dir() or not material_dir.name.isdigit():
            continue
        if material is not None and int(material_dir.name) != material:
            continue
        images_dir = material_dir / "pdf_images"
        if not images_dir.is_dir():
            continue
        for path in sorted(images_dir.iterdir()):
            if path.suffix.lower() not in IMAGE_SUFFIXES or not path.is_file():
                continue
            if only and not path.stem.startswith(only):
                continue
            yield material_dir, path

def load_manifest(path: Path) -> dict:
    try:
        return json.loads(path.read_text("utf-8"))
    except Exception:
        return {}

def save_manifest(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)

def backup(materials_dir: Path, path: Path, material_dir: Path) -> Path:
    bdir = backup_dir_for(materials_dir, material_dir)
    bdir.mkdir(parents=True, exist_ok=True)
    target = bdir / path.name
    if not target.exists():
        shutil.copy2(path, target)
    return target

def restore_all(materials_dir: Path, material: int | None, only: str | None) -> int:
    restored = 0
    failed_paths = []
    for material_dir, path in iter_assets(materials_dir, material, only):
        backup_path = backup_dir_for(materials_dir, material_dir) / path.name
        if backup_path.exists():
            for attempt in range(2):  # 重试一次
                try:
                    shutil.copy2(backup_path, path)
                    os.chmod(path, 0o644)  # 显式赋权，规避挂载卷 uid 不匹配
                    backup_path.unlink()
                    restored += 1
                    break
                except PermissionError as e:
                    if attempt == 0:
                        time.sleep(0.2)
                        continue
                    failed_paths.append((str(path), str(e)))
    if failed_paths:
        print("以下文件还原失败（PermissionError）：")
        for p, e in failed_paths:
            print(f"  {p}: {e}")
        return -1
    return restored

def main() -> int:
    ap = argparse.ArgumentParser(description="批量清洗 PDF 配图资产")
    ap.add_argument("--root", default=None, help="material_assets 目录，默认取 uploads/material_assets")
    ap.add_argument("--material", type=int, default=None, help="只处理某个 material_id")
    ap.add_argument("--only", default=None, help="只处理文件名前缀匹配的图，如 p80_img1")
    ap.add_argument("--limit", type=int, default=0, help="最多处理多少张（0=全部）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--restore", action="store_true", help="从备份目录还原")
    ap.add_argument("--force", action="store_true", help="已有备份也重新处理")
    ap.add_argument("--include-color", action="store_true",
                    help="彩色图也做只抬白场的轻度处理（默认跳过）")
    args = ap.parse_args()

    if args.root:
        materials_dir = Path(args.root).resolve()
    else:
        from app.utils.paths import get_uploads_dir  # type: ignore

        materials_dir = get_uploads_dir().resolve() / "material_assets"
    if not materials_dir.is_dir():
        print(f"material_assets 不存在: {materials_dir}")
        return 2

    if args.restore:
        n = restore_all(materials_dir, args.material, args.only)
        if n < 0:
            print("还原失败，详见上方列表；备份已保留，修复权限后可重试")
            return 1
        print(f"已还原 {n} 张")
        return 0

    # 单实例锁（锁文件在临时目录，dry-run 也不碰数据区）
    lock_path = lock_path_for(materials_dir)
    # 先尝试读取已有 pid（不创建文件）
    existing_pid = "unknown"
    if lock_path.exists():
        try:
            existing_pid = lock_path.read_text().strip() or "unknown"
        except Exception:
            pass
    # O_RDWR 不截断：别在别人持锁时把它的 pid 抹掉
    lock_fd = os.fdopen(os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644), "r+")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"another instance is running (pid={existing_pid})")
        lock_fd.close()
        return 2
    try:
        lock_fd.seek(0)
        lock_fd.truncate()
        lock_fd.write(str(os.getpid()))
        lock_fd.flush()

        manifest_path = materials_dir / MANIFEST
        manifest = load_manifest(manifest_path)
        stats = {"total": 0, "applied": 0, "skipped_other": 0, "skipped_done": 0, "failed": 0,
                 "kind": {"text": 0, "color": 0, "photo": 0}, "reason": {}}
        applied_keys = set()
        started = time.time()
        for material_dir, path in iter_assets(materials_dir, args.material, args.only):
            if args.limit and stats["total"] >= args.limit:
                break
            stats["total"] += 1
            key = f"{material_dir.name}/{path.name}"
            backup_path = backup_dir_for(materials_dir, material_dir) / path.name
            if backup_path.exists() and not args.force:
                if backup_path.stat().st_size == path.stat().st_size and \
                        backup_path.read_bytes() == path.read_bytes():
                    backup_path.unlink()  # 之前还原过但没清备份，当作未处理
                else:
                    stats["skipped_done"] += 1
                    continue
            # --force 时也从备份（真·原图）出发，避免对已放大过的图二次插值
            src_path = backup_path if backup_path.exists() else path
            try:
                with Image.open(src_path) as image:
                    image.load()
                    kind = classify_figure(image)
                    if kind == "text":
                        out, meta = enhance_figure(image)
                    elif kind == "color" and args.include_color:
                        out, meta = enhance_color_figure(image)  # 只抬白场，不动色相
                    else:
                        stats["skipped_other"] += 1
                        stats["kind"][kind] += 1
                        continue
                    save_kwargs = {}
                    if path.suffix.lower() in {".jpg", ".jpeg"}:
                        save_kwargs = {"format": "JPEG", "quality": 92}
                    else:
                        save_kwargs = {"format": "PNG"}
                    if not meta.get("applied"):
                        stats["skipped_other"] += 1
                        stats["kind"][kind] += 1
                        why = meta.get("reason", "?")
                        stats["reason"][why] = stats["reason"].get(why, 0) + 1
                        if args.dry_run:
                            print(f"[skip] {key}: {why} halo={meta.get('halo')}")
                        continue
                    if args.dry_run:
                        stats["applied"] += 1
                        stats["kind"][kind] += 1
                        if kind == "text":
                            print(f"[dry] {key}: {meta['size_before']} -> {meta['size_after']}")
                        else:
                            print(f"[dry] {key}: white {meta['white_before']} -> {meta['white_after']}")
                        continue
                    backup(materials_dir, path, material_dir)
                    tmp = path.with_name(path.stem + ".tmp" + path.suffix)
                    out.save(tmp, **save_kwargs)
                    tmp.replace(path)
                    stats["applied"] += 1
                    stats["kind"][kind] += 1
                    applied_keys.add(key)
                    manifest[key] = {"kind": kind, **{k: v for k, v in meta.items() if k != "kind"}}
            except Exception as exc:
                stats["failed"] += 1
                print(f"[fail] {key}: {exc}")
        if not args.dry_run and applied_keys:
            # 累积保存：本次真正落盘的 key 已在 manifest 里，其余 material 的历史记录必须保留
            # （skipped_* 从来不会写进 manifest，不需要再按 applied_keys 重建）
            save_manifest(manifest_path, manifest)
        elapsed = time.time() - started
        print(json.dumps({**stats, "elapsed_s": round(elapsed, 1), "root": str(materials_dir)},
                         ensure_ascii=False))
        return 0
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            lock_fd.close()
        except Exception:
            pass

if __name__ == "__main__":
    raise SystemExit(main())