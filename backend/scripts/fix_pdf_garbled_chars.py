"""用少量 OCR 页校正 PDF 抽取里的坏字形。

这本书的 PDF 文本层是"错映射"的（字体 ToUnicode 指错，焊→瀊、调→謃、
艺→腺、在→嘨…），不是抽取器写错，换解析库也救不了，只能靠 OCR 反推。

做法：
1. 只 OCR 十几页有代表性的正文页；
2. 先把"页内行"对齐（行级 difflib），再在相似度高的行对里做字级对齐，
   只统计长度相同的替换块 → 每个坏字投票；
3. 票数够、且候选字在 OCR 语料里也见过 → 收进映射表；
4. 映射表全局应用到整本书（坏映射是逐字一致的，所以十几页足以覆盖常用字）。

用法::

    PYTHONPATH=/app python3 /app/scripts/fix_pdf_garbled_chars.py 9 --ocr-dir /tmp/ocr --dry
    PYTHONPATH=/app python3 /app/scripts/fix_pdf_garbled_chars.py 9 --ocr-dir /tmp/ocr --apply
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import difflib
import logging
import re
import sys
from pathlib import Path

from sqlalchemy import text

from app.database import async_session_maker
from app.models import Material
from app.services.retrieval_projection_service import RetrievalProjectionService

log = logging.getLogger("fix-garble")

PAGE_MARK = re.compile(r"^\[\s*第\s*(\d+)\s*页\s*\]$")
IMAGE_REF = re.compile(r"^!\[[^\]]*\]\([^)]*\)$")
CJK = re.compile(r"[\u4e00-\u9fff]")
WS = re.compile(r"\s+")


def norm(value: str) -> str:
    return WS.sub("", value)


def page_split(content: str) -> dict[int, list[str]]:
    pages: dict[int, list[str]] = {}
    current: int | None = None
    for line in content.split("\n"):
        m = PAGE_MARK.match(line.strip())
        if m:
            current = int(m.group(1))
            pages[current] = []
        elif current is not None and not IMAGE_REF.match(line.strip()):
            if line.strip():
                pages[current].append(norm(line))
    return pages


def find_ocr(ocr_dir: Path, page_no: int) -> Path | None:
    for cand in (ocr_dir / f"p{page_no:03d}.txt", ocr_dir / "m9" / f"p{page_no:03d}.txt"):
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    return None


def collect(pages: dict[int, list[str]], ocr_dir: Path):
    """整页字符级对齐：绝大多数字符两边一致，长匹配块能把偏移锚住。

    只在“长度相同、且很短”的替换块里投票（真实坏字形都是 1:1 的），
    这样 OCR 自己多认/漏认的字会落到 insert/delete 里被丢掉。
    """
    votes: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    samples: dict[str, str] = {}
    used = 0
    ocr_chars: collections.Counter[str] = collections.Counter()

    for page_no, ext_lines in sorted(pages.items()):
        f = find_ocr(ocr_dir, page_no)
        if not f:
            continue
        ext = "".join(ext_lines)
        ocr = norm(f.read_text(encoding="utf-8", errors="ignore"))
        if len(ext) < 200 or len(ocr) < 200:
            continue
        used += 1
        ocr_chars.update(ch for ch in ocr if CJK.match(ch))

        sm = difflib.SequenceMatcher(None, ext, ocr, autojunk=False)
        matched = sum(b.size for b in sm.get_matching_blocks() if b.size)
        if matched / max(len(ext), 1) < 0.55:
            continue
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag != "replace" or (i2 - i1) != (j2 - j1) or (i2 - i1) > 3:
                continue
            for k in range(i2 - i1):
                x, y = ext[i1 + k], ocr[j1 + k]
                if x == y or not (CJK.match(x) and CJK.match(y)):
                    continue
                votes[x][y] += 1
                if x not in samples:
                    idx = i1 + k
                    samples[x] = ext[max(0, idx - 10):idx + 12]
    return votes, samples, used, ocr_chars


def build_map(
    votes: dict[str, collections.Counter[str]],
    freq: collections.Counter[str],
    ocr_chars: collections.Counter[str],
    min_votes: int = 2,
) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for bad, counter in votes.items():
        good, n = counter.most_common(1)[0]
        share = n / sum(counter.values())
        if n < min_votes or share < 0.6:
            continue
        if ocr_chars[good] < 2:
            # OCR 只见过一次的字，八成是 OCR 自己认错了
            continue
        if freq[bad] == 0:
            continue
        mapping[bad] = good
    return mapping


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("material_id", type=int)
    ap.add_argument("--ocr-dir", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--min-votes", type=int, default=2)
    args = ap.parse_args()

    async with async_session_maker() as db:
        content = (
            await db.execute(text("select content from materials where id = :i"), {"i": args.material_id})
        ).scalar()
        if not content:
            log.error("material %s has no content", args.material_id)
            return 2

        pages = page_split(content)
        freq = collections.Counter(ch for ch in content if CJK.match(ch))
        votes, samples, used, ocr_chars = collect(pages, Path(args.ocr_dir))
        mapping = build_map(votes, freq, ocr_chars, args.min_votes)

        print(f"OCR pages used: {used} / {len(pages)}")
        print(f"candidate bad chars: {len(votes)}   accepted pairs: {len(mapping)}")
        for bad, good in sorted(mapping.items(), key=lambda kv: -freq[kv[0]]):
            print(
                f"  {bad}->{good}  votes={dict(votes[bad])}  n_in_book={freq[bad]}"
                f"  ctx={samples.get(bad, '')!r}"
            )

        replaced = sum(content.count(b) for b in mapping)
        print(f"\nwould replace {replaced} chars in material {args.material_id}")

        if args.apply and mapping:
            fixed = content.translate(str.maketrans(mapping))
            await db.execute(
                text("update materials set content = :c where id = :i"), {"c": fixed, "i": args.material_id}
            )
            await db.commit()
            material = await db.get(Material, args.material_id)
            if material is not None:
                await RetrievalProjectionService(db).prepare_refresh(material, user_id=int(material.user_id))
                await db.commit()
            print("APPLIED + projection=pending")
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(asyncio.run(main()))
