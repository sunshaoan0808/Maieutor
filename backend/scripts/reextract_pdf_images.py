"""Re-extract embedded PDF figures for existing materials.

The previous extractor capped each document at 40 figures and stopped scanning
past that point, so a 460-page textbook ended up with figures only for pages
12-38. This script re-runs extraction with ``MATERIAL_MAX_EMBEDDED_IMAGES``
(default 600) in 50-page batches, strips stale ``pdf_images`` references first
(idempotent), and marks the retrieval projection pending so the RAG vectors are
rebuilt from the new content.

Usage:
    python3 scripts/reextract_pdf_images.py 9
    python3 scripts/reextract_pdf_images.py            # every PDF material
    python3 scripts/reextract_pdf_images.py --dry 9    # count only, no writes
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import select

from app.database import async_session_maker
from app.models.material import Material
from app.services.material_service import attach_pdf_figures, _strip_pdf_figure_refs
from app.services.retrieval_projection_service import RetrievalProjectionService


async def run(ids: list[int], *, dry: bool) -> int:
    async with async_session_maker() as db:
        stmt = select(Material).where(Material.file_type.ilike("pdf"))
        if ids:
            stmt = stmt.where(Material.id.in_(ids))
        materials = (await db.scalars(stmt.order_by(Material.id))).all()
        if not materials:
            print("no pdf materials matched")
            return 1
        projections = RetrievalProjectionService(db)
        for material in materials:
            if not material.file_path:
                print(f"M{material.id}: no file_path, skip")
                continue
            before_refs = (material.content or "").count("pdf_images/")
            if dry:
                print(f"M{material.id} {(material.title or '')[:28]}: current refs={before_refs} (dry)")
                continue
            count = await attach_pdf_figures(material, material.file_path)
            after_refs = (material.content or "").count("pdf_images/")
            await projections.prepare_refresh(material, user_id=int(material.user_id))
            await db.commit()
            print(
                f"M{material.id} {(material.title or '')[:28]}: images={count} "
                f"refs {before_refs}->{after_refs} content_len={len(material.content or '')} "
                f"projection=pending"
            )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("ids", nargs="*", type=int)
    parser.add_argument("--dry", action="store_true")
    args = parser.parse_args()
    return asyncio.run(run(args.ids, dry=args.dry))


if __name__ == "__main__":
    sys.exit(main())
