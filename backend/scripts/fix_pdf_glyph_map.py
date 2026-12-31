"""用人工核对过的映射表修复 PDF 字体 ToUnicode 错映射造成的错字。

用法（容器内）:
  PYTHONPATH=/app python3 /app/scripts/fix_pdf_glyph_map.py 9 --dry
  PYTHONPATH=/app python3 /app/scripts/fix_pdf_glyph_map.py 9 --apply

映射表: scripts/pdf_glyph_fix_map.json
  phrase 先替换（被顶替的是常用字，必须靠上下文，避免误伤同形常用字）
  char   后替换（这些字形在中文里不会合法出现，单字替换安全）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

from sqlalchemy import text

from app.database import async_session_maker
from app.models.material import Material
from app.services.retrieval_projection_service import RetrievalProjectionService

CJK = re.compile(r"[\u4e00-\u9fff]")
MAP_PATH = Path(__file__).with_name("pdf_glyph_fix_map.json")


def load_map() -> tuple[list[tuple[str, str]], dict[str, str]]:
    raw = json.loads(MAP_PATH.read_text(encoding="utf-8"))
    phrases = [(a, b) for a, b in raw["phrase"] if a != b]
    # 长串优先，避免 "工腺" 抢在 "工腺艺" 之类更长规则前
    phrases.sort(key=lambda kv: -len(kv[0]))
    chars = {k: v for k, v in raw["char"].items() if k != v}
    return phrases, chars


def sample(content: str, token: str, width: int = 14) -> str:
    m = re.search(re.escape(token), content)
    if not m:
        return ""
    s = content[max(0, m.start() - width): m.start() + len(token) + width]
    return s.replace("\n", " ").replace("\u3000", " ")


def fix(content: str, phrases: list[tuple[str, str]], chars: dict[str, str]):
    counts: list[tuple[str, str, int]] = []
    out = content
    for bad, good in phrases:
        n = out.count(bad)
        if n:
            counts.append((bad, good, n))
            out = out.replace(bad, good)
    for bad, good in chars.items():
        n = out.count(bad)
        if n:
            counts.append((bad, good, n))
            out = out.translate(str.maketrans({bad: good}))
    return out, counts


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("material_id", type=int)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--show", type=int, default=0, help="apply 后打印前 N 段校对")
    args = ap.parse_args()

    phrases, chars = load_map()
    async with async_session_maker() as db:
        content = (
            await db.execute(
                text("select content from materials where id = :i"), {"i": args.material_id}
            )
        ).scalar()
        if not content:
            print(f"material {args.material_id} has no content")
            return 2

        fixed, counts = fix(content, phrases, chars)
        counts.sort(key=lambda kv: -kv[2])
        total = 0
        for bad, good, n in counts:
            total += n
            print(f"{bad} -> {good}\t{n}\t{sample(content, bad)!r}")
        hit = sum(1 for b, _ in phrases if b in content) + sum(1 for b in chars if b in content)
        print(f"\nrules hit {hit}/{len(phrases) + len(chars)}   tokens replaced: {total}")
        print(f"content {len(content)} -> {len(fixed)} chars")

        if not args.apply:
            print("dry run only (pass --apply to write)")
            return 0

        if total == 0:
            print("nothing to do")
            return 0

        await db.execute(
            text("update materials set content = :c where id = :i"),
            {"c": fixed, "i": args.material_id},
        )
        await db.commit()
        material = await db.get(Material, args.material_id)
        if material is not None:
            await RetrievalProjectionService(db).prepare_refresh(
                material, user_id=int(material.user_id)
            )
            await db.commit()
        print("APPLIED + projection=pending")

        if args.show:
            for para in fixed.split("\n\n")[1:1 + args.show]:
                print("---", para[:180].replace("\n", " "))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
