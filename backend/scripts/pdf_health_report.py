"""PDF 文字层体检 + 按体检结果分流（CLI）。

用法（容器内）:
  PYTHONPATH=/app python3 /app/scripts/pdf_health_report.py            # 全部资料体检，写库，不改正文
  PYTHONPATH=/app python3 /app/scripts/pdf_health_report.py --material 9
  PYTHONPATH=/app python3 /app/scripts/pdf_health_report.py --material 9 --apply   # 修字 + 重建投影
  PYTHONPATH=/app python3 /app/scripts/pdf_health_report.py --deep     # 字体深检（fontTools 统计真实轮廓）

分流规则见 app/utils/pdf_health.py：
  ok              文字层健康，直接入库
  repair_with_map 坏字但映射表能修 → 就地修并重建投影（不重跑 OCR）
  needs_review    映射表无能命中 → LLM 定向校正 / 人工核
  ocr_recommended 文字层缺失或大面积图像页 → 才上 OCR 兜底
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import select

from app.database import async_session_maker
from app.models.material import Material
from app.services.retrieval_projection_service import RetrievalProjectionService
from app.utils import pdf_health
from app.utils.paths import from_repo_relative


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--material", type=int, default=0, help="只处理指定资料 id")
    ap.add_argument("--apply", action="store_true", help="按 verdict 修字并重建投影")
    ap.add_argument("--deep", action="store_true", help="字体深检（慢）")
    args = ap.parse_args()

    async with async_session_maker() as db:
        stmt = select(Material).order_by(Material.id)
        if args.material:
            stmt = stmt.where(Material.id == args.material)
        rows = (await db.execute(stmt)).scalars().all()
        if not rows:
            print("no materials")
            return 1

        print(
            f"{'id':>3}  {'pages':>5} {'han':>7} {'坏字率':>7} {'映射命中':>6}  {'verdict':<16} title"
        )
        changed = 0
        for m in rows:
            path = from_repo_relative(m.file_path) if m.file_path else None
            if path is not None and not Path(path).exists():
                path = None
            report = await asyncio.to_thread(
                pdf_health.analyze_pdf, path, m.content, args.deep
            )
            text = report["text"]
            pages = (report.get("pages") or {}).get("pages", 0)
            print(
                f"{m.id:>3}  {pages:>5} {text['han_chars']:>7} "
                f"{text['rare_ratio']:>7.2%} {text['map_hits']:>6}  "
                f"{report['verdict']:<16} {(m.title or '')[:28]}"
            )
            for action in report.get("actions", []):
                print(f"      · {action}")

            if args.apply and report["verdict"] == "repair_with_map" and m.content:
                repaired, stats = await asyncio.to_thread(
                    pdf_health.repair_content, m.content
                )
                if repaired != m.content:
                    m.content = repaired  # ORM 写会同步刷新 content_hash
                    report["repair"] = {
                        "applied": True,
                        "rules": stats["rules"],
                        "total": stats["total"],
                    }
                    report["text_after_repair"] = pdf_health.analyze_text(repaired)
                    await RetrievalProjectionService(db).prepare_refresh(
                        m, user_id=int(m.user_id)
                    )
                    changed += 1
                    print(
                        f"      ✓ 修字 {stats['rules']} 条规则 / {stats['total']} 处，投影置 pending"
                    )
            m.extraction_report = pdf_health.to_json(report)

        await db.commit()
        print(f"\n体检报告已写库 {len(rows)} 条；修字重建投影 {changed} 件")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
