"""只读盘点配图资产：分类 + 脏度统计，产出 JSON / Markdown 报告。

**绝不写入 material_assets**：本脚本只 ``Image.open`` 读取，不备份、不修改、
不删除任何图片；输出仅落到 ``--out-json`` / ``--out-md`` 指定的路径。

用法（容器内或宿主 venv 均可）::

    python -m scripts.audit_figures_readonly \
        --out-json docs/qa/figure-audit-20261216.json \
        --out-md docs/qa/figure-audit-20261216.md

    # 也可直接跑脚本
    python scripts/audit_figures_readonly.py --root /path/to/material_assets

分类与脏度判定复用生产实现：
* ``app.services.figure_enhance.classify_figure`` -> ``text`` / ``color`` / ``photo``
* ``app.services.scan_page_enhance.needs_cleanup``（内部用 ``background_stats``）
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

if __package__ in (None, ""):  # 允许 python scripts/audit_figures_readonly.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.figure_enhance import classify_figure  # noqa: E402
from app.services.scan_page_enhance import needs_cleanup  # noqa: E402

try:  # detect_content_bbox 可能尚未实现：存在才用，绝不改动它
    from app.services.scan_page_enhance import detect_content_bbox  # type: ignore  # noqa: E402
except Exception:  # ImportError / AttributeError
    detect_content_bbox = None  # type: ignore[assignment]

DEFAULT_ROOT = "/var/lib/docker/volumes/maieutor_uploads/_data/material_assets"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
MAX_DIRTY_EXAMPLES = 10
# issues.md 记录：上一轮只评估过 material 9 的 795 张 pdf_images。
PREVIOUSLY_EVALUATED = {9: 795}


def iter_material_images(materials_dir: Path):
    """按 material_id 升序产出 ``(material_id, path)``。

    只进入数字命名的 material 目录；递归子目录（如 ``pdf_images`` /
    ``lesson_figures``）；跳过备份目录、manifest 等非图片文件。
    """
    material_dirs = [
        d for d in materials_dir.iterdir()
        if d.is_dir() and d.name.isdigit()
    ]
    for material_dir in sorted(material_dirs, key=lambda d: int(d.name)):
        material_id = int(material_dir.name)
        for path in sorted(material_dir.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            # 跳过备份目录里的图，避免把历史副本算进盘点
            if any("backup" in part.lower() for part in path.relative_to(material_dir).parts[:-1]):
                continue
            yield material_id, path


def _new_material(material_id: int) -> dict:
    return {
        "material_id": material_id,
        "images": 0,
        "class": {"text": 0, "color": 0, "photo": 0},
        "needs_cleanup": 0,
        # 需清洗中按能否安全走文档漂洗拆分：text 可清洗，color/photo 受保护
        "cleanable_text": 0,
        "protected": 0,
        "dirty_ratio": 0.0,
        "dirty_examples": [],
        "unreadable": 0,
        # 内部累加用，最终会转成对外字段
        "_readable": 0,
        "_crop_evaluated": 0,
        "_crop_savable": 0,
        "_crop_savings_sum": 0.0,
    }


def audit(materials_dir: Path) -> dict:
    materials: dict[int, dict] = {}
    totals = {
        "images": 0,
        "text": 0,
        "color": 0,
        "photo": 0,
        "needs_cleanup": 0,
        "cleanable_text": 0,
        "protected": 0,
        "clean": 0,
        "unreadable": 0,
        "by_ext": {},
    }

    for material_id, path in iter_material_images(materials_dir):
        mat = materials.setdefault(material_id, _new_material(material_id))
        ext = path.suffix.lower().lstrip(".")
        totals["by_ext"][ext] = totals["by_ext"].get(ext, 0) + 1
        mat["images"] += 1
        totals["images"] += 1

        try:
            with Image.open(path) as im:
                im.load()
                kind = classify_figure(im)
                dirty = needs_cleanup(im)
                crop_savings = None
                if detect_content_bbox is not None:
                    try:
                        bbox = detect_content_bbox(im)
                    except Exception:
                        bbox = None
                    if bbox is not None:
                        left, top, right, bottom = bbox
                        area = max(0, right - left) * max(0, bottom - top)
                        full = im.width * im.height
                        if full > 0:
                            crop_savings = max(0.0, 1.0 - area / full)
        except Exception:
            mat["unreadable"] += 1
            totals["unreadable"] += 1
            continue

        mat["_readable"] += 1
        mat["class"][kind] += 1
        totals[kind] += 1
        if dirty:
            mat["needs_cleanup"] += 1
            totals["needs_cleanup"] += 1
            if kind == "text":
                mat["cleanable_text"] += 1
                totals["cleanable_text"] += 1
            else:
                mat["protected"] += 1
                totals["protected"] += 1
            if len(mat["dirty_examples"]) < MAX_DIRTY_EXAMPLES:
                mat["dirty_examples"].append(path.name)
        else:
            totals["clean"] += 1
        if crop_savings is not None:
            mat["_crop_evaluated"] += 1
            if crop_savings > 0.05:
                mat["_crop_savable"] += 1
            mat["_crop_savings_sum"] += crop_savings

    material_rows = []
    for material_id in sorted(materials):
        mat = materials[material_id]
        readable = mat["_readable"]
        mat["dirty_ratio"] = round(mat["needs_cleanup"] / readable, 4) if readable else 0.0
        if mat["_crop_evaluated"]:
            mat["crop"] = {
                "evaluated": mat["_crop_evaluated"],
                "savable": mat["_crop_savable"],
                "avg_savings_ratio": round(
                    mat["_crop_savings_sum"] / mat["_crop_evaluated"], 4
                ),
            }
        for key in ("_readable", "_crop_evaluated", "_crop_savable", "_crop_savings_sum"):
            mat.pop(key, None)
        material_rows.append(mat)

    totals["by_ext"] = dict(sorted(totals["by_ext"].items()))
    return {
        "root": str(materials_dir),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "totals": totals,
        "materials": material_rows,
    }


def _pct(part: int, whole: int) -> str:
    return f"{part / whole * 100:.1f}%" if whole else "0.0%"


def render_markdown(report: dict, elapsed_s: float) -> str:
    totals = report["totals"]
    materials = report["materials"]
    images = totals["images"]
    readable = images - totals["unreadable"]
    dirty = totals["needs_cleanup"]
    ranked = sorted(
        (m for m in materials if m["images"]),
        key=lambda m: (m["dirty_ratio"], m["needs_cleanup"]),
        reverse=True,
    )
    worst = ranked[:3]

    lines = []
    lines.append("# 配图只读盘点（2026-12-16）")
    lines.append("")
    lines.append(
        f"**结论**：共扫描 {images} 张配图（可读 {readable}，不可读 {totals['unreadable']}），"
        f"其中 {dirty} 张触发白底/灰边口径（{_pct(dirty, readable)}），"
        f"安全走文档漂洗的 text 类 {totals['cleanable_text']} 张，"
        f"color/photo 保护类 {totals['protected']} 张（不按白底漂洗）；"
        f"分类为 text {totals['text']} / color {totals['color']} / photo {totals['photo']}。"
    )
    lines.append("")
    lines.append(f"- 数据根目录：`{report['root']}`")
    lines.append(f"- 生成时间（UTC）：{report['generated_at']}")
    lines.append(f"- 扫描耗时：{elapsed_s:.1f}s")
    lines.append("- 本报告为只读盘点：未修改、未删除、未备份任何图片。")
    lines.append("")

    lines.append("## 总量（按 material）")
    lines.append("")
    lines.append("| material | 图片 | text | color | photo | 需清洗 | 可清洗(text) | 保护(color/photo) | dirty_ratio | 不可读 |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for m in materials:
        lines.append(
            f"| {m['material_id']} | {m['images']} | {m['class']['text']} | "
            f"{m['class']['color']} | {m['class']['photo']} | {m['needs_cleanup']} | "
            f"{m['cleanable_text']} | {m['protected']} | "
            f"{m['dirty_ratio']:.4f} | {m['unreadable']} |"
        )
    lines.append(
        f"| **合计** | **{images}** | **{totals['text']}** | **{totals['color']}** | "
        f"**{totals['photo']}** | **{dirty}** | **{totals['cleanable_text']}** | "
        f"**{totals['protected']}** | **{_pct(dirty, readable)}** | "
        f"**{totals['unreadable']}** |"
    )
    lines.append("")
    by_ext = ", ".join(f"{k} {v}" for k, v in totals["by_ext"].items()) or "无"
    lines.append(f"扩展名分布：{by_ext}。")
    lines.append("")

    lines.append("## 已评估 / 未评估对照")
    lines.append("")
    prev_total = sum(PREVIOUSLY_EVALUATED.values())
    lines.append(
        f"- 历史记录（`issues.md`）：仅评估过 material 9 的 {prev_total} 张 `pdf_images`。"
    )
    lines.append(
        f"- 本轮覆盖 {len(materials)} 个 material、{images} 张图；"
        f"material 9 的 {prev_total} 张 `pdf_images` 被重新扫描核对，"
        f"其 `lesson_figures` 及其余 material 此前未评估。"
    )
    previously_ids = set(PREVIOUSLY_EVALUATED)
    new_images = images - prev_total
    new_materials = sorted(m["material_id"] for m in materials if m["material_id"] not in previously_ids)
    lines.append(
        f"- 从未评估覆盖过的图片约 {new_images} 张"
        f"（含 material 9 的 `lesson_figures`，以及 material "
        f"{', '.join(map(str, new_materials)) or '无'} 的全部）。"
    )
    lines.append("")

    lines.append("## 最脏的 material（按 dirty_ratio）")
    lines.append("")
    if worst:
        for m in worst:
            examples = "、".join(m["dirty_examples"][:3]) or "—"
            lines.append(
                f"- material {m['material_id']}：dirty_ratio {m['dirty_ratio']:.4f}"
                f"（{m['needs_cleanup']}/{m['images']}），示例：{examples}"
            )
    else:
        lines.append("- 无可统计数据。")
    lines.append("")

    lines.append("## 建议下一步")
    lines.append("")
    suggestions = []
    if dirty:
        top = ", ".join(f"material {m['material_id']}（{m['dirty_ratio']:.4f}）" for m in worst)
        suggestions.append(
            f"优先复核 dirty_ratio 最高的 {top}，确认这些图确属需清洗的灰底/线稿，再决定是否纳入清洗范围。"
        )
    color_total = totals["color"]
    if color_total:
        suggestions.append(
            f"color 类共 {color_total} 张（{_pct(color_total, readable)}），"
            "若沿用现有清洗策略需先确认彩色档的保色/抬白场门控是否适用，避免洗掉颜色层次。"
        )
    if totals["unreadable"]:
        suggestions.append(
            f"有 {totals['unreadable']} 张不可读，建议单独核查文件完整性与格式支持（如 webp 解码），"
            "再决定是否需要重抽。"
        )
    if not suggestions:
        suggestions.append("本次未发现明显脏图，建议保持现状并定期复跑本盘点脚本。")
    for i, s in enumerate(suggestions[:3], 1):
        lines.append(f"{i}. {s}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="只读盘点配图资产（不修改任何图片）")
    ap.add_argument("--root", default=DEFAULT_ROOT, help="material_assets 目录")
    ap.add_argument("--out-json", default=None, help="JSON 报告输出路径")
    ap.add_argument("--out-md", default=None, help="Markdown 报告输出路径")
    args = ap.parse_args()

    materials_dir = Path(args.root).resolve()
    if not materials_dir.is_dir():
        print(f"material_assets 不存在: {materials_dir}", file=sys.stderr)
        return 2

    started = time.time()
    report = audit(materials_dir)
    elapsed = time.time() - started

    if args.out_json:
        out_json = Path(args.out_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    if args.out_md:
        out_md = Path(args.out_md)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(render_markdown(report, elapsed), "utf-8")

    summary = {
        "elapsed_s": round(elapsed, 1),
        "root": report["root"],
        **report["totals"],
    }
    print(json.dumps(summary, ensure_ascii=False))
    if not args.out_json and not args.out_md:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
