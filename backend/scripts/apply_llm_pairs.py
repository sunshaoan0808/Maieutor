"""把 LLM 校正出来的「错字→正字」逐条落库（带人工复核清单）。

llm_fix_residual.py 只负责产出候选（/tmp/llm_fix_pairs.jsonl），本脚本负责：
1. 按 --accept 白名单挑要用的行（默认全收，--skip 用来剔掉复核不过的）；
2. 每条按 start 偏移回到原文核对一遍，对不上退回"整句唯一匹配"，仍不唯一就跳过；
3. 打印坏字率前后对比，--apply 才写库并置投影 pending。

为什么要人工复核清单：同一个错字形在不同语境下对应不同正字（戇 一处读"指"、一处读"窄"、
一处读"中"），模型偶尔也会给错，脚本一律只执行白名单里的条目。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import text

from app.database import async_session_maker
from app.models.material import Material
from app.services.retrieval_projection_service import RetrievalProjectionService
from app.utils import pdf_health


def load_rows(path: str) -> list[dict]:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def apply_one(content: str, row: dict) -> tuple[str, bool]:
    """按偏移精确替换；偏移对不上时退回唯一整句匹配。"""
    before = row["from"]
    after = row["to"]
    start = int(row.get("start") or 0)
    if content[start:start + len(before)] == before:
        return content[:start] + after + content[start + len(before):], True
    if content.count(before) == 1:
        return content.replace(before, after, 1), True
    return content, False


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("material_id", type=int)
    ap.add_argument("--pairs", default="/tmp/llm_fix_pairs.jsonl")
    ap.add_argument("--accept", default="", help="行号白名单，如 4,5,7；空=全收")
    ap.add_argument("--skip", default="", help="要剔除的行号，如 1,2,3")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    rows = load_rows(args.pairs)
    keep = {int(x) for x in args.accept.split(",") if x.strip()} if args.accept.strip() else set(range(1, len(rows) + 1))
    keep -= {int(x) for x in args.skip.split(",") if x.strip()}

    async with async_session_maker() as db:
        content = (
            await db.execute(text("select content from materials where id = :i"), {"i": args.material_id})
        ).scalar()
        if not content:
            print(f"material {args.material_id} has no content")
            return 2

        before_report = pdf_health.analyze_text(content)
        fixed = content
        applied = 0
        for idx, row in enumerate(rows, 1):
            if idx not in keep:
                print(f"skip #{idx}: {' '.join(c['from'] + '→' + c['to'] for c in row['changes'])}")
                continue
            fixed, ok = apply_one(fixed, row)
            if ok:
                applied += 1
            else:
                print(f"miss #{idx}: 偏移与整句都对不上，跳过 {row['from'][:30]!r}")

        after_report = pdf_health.analyze_text(fixed)
        print(
            f"句子 {applied}/{len(keep)} 应用；坏字率 "
            f"{before_report['rare_ratio'] * 100:.3f}% ({before_report['rare_hits']} 次) → "
            f"{after_report['rare_ratio'] * 100:.3f}% ({after_report['rare_hits']} 次)"
        )
        print(f"content {len(content)} -> {len(fixed)} chars")
        if not args.apply:
            print("dry run only (pass --apply to write)")
            return 0
        if applied == 0:
            print("nothing to do")
            return 0

        await db.execute(
            text("update materials set content = :c where id = :i"),
            {"c": fixed, "i": args.material_id},
        )
        await db.commit()
        material = await db.get(Material, args.material_id)
        if material is not None:
            await RetrievalProjectionService(db).prepare_refresh(material, user_id=int(material.user_id))
            await db.commit()
        print("APPLIED + projection=pending")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
