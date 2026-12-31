"""LLM 定向校正：只吃「映射表修不掉的残字」，不动其他任何字。

为什么要它：ToUnicode 错映射留下的残字（`戇`/`載`/`嚋`）是「同一个错字形在不同上下文指代不同正字」，
规则表无法安全替换；但句子里其余 99.9% 的字是对的，模型只看这一句就够判断——比全本 OCR 快几个数量级，
也不会像 OCR 那样把 `掩模` 读成 `捧模`。

安全阀（缺一不可，否则放弃该句）：
  1. 长度必须不变（只允许等长替换，不许删字添字）
  2. 被改的位置必须原本就是坏字（不是坏字的一律不许动）
  3. 替换后的字必须常用（jieba 词频表命中）

用法（容器内）:
  PYTHONPATH=/app python3 /app/scripts/llm_fix_residual.py --material 9 --dry
  PYTHONPATH=/app python3 /app/scripts/llm_fix_residual.py --material 9 --apply
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys

from sqlalchemy import select

from app.ai.factory import AIProviderFactory
from app.database import async_session_maker
from app.models.material import Material
from app.services.retrieval_projection_service import RetrievalProjectionService
from app.utils import pdf_health

SENT_SPLIT = re.compile(r"[^。！？；\n]*[。！？；\n]?")
MAX_SENT = 400

SYSTEM = (
    "你是中文印刷书稿的校对器。给定一句话，其中个别汉字因为 PDF 字体映射错误变成了生僻字或近形字。\n"
    "只输出「错字 → 正字」的替换对，不要改写句子、不要解释。\n"
    "严格 JSON：{\"changes\": [{\"bad\": \"错字\", \"good\": \"正字\"}]}\n"
    "要求：good 必须是这个语境下成立的常用汉字；拿不准就输出 {\"changes\": []}，宁可少改不要改错。"
)


def rare_chars() -> set[str]:
    is_common, _ = pdf_health._common_char_probe()
    return is_common


def find_sentences(content: str, limit: int) -> list[tuple[int, str]]:
    is_common, _ = pdf_health._common_char_probe()
    out: list[tuple[int, str]] = []
    pos = 0
    for m in SENT_SPLIT.finditer(content):
        chunk = m.group(0)
        if not chunk:
            continue
        if len(chunk) <= MAX_SENT and pdf_health.CJK.search(chunk):
            if any(not is_common(ch) for ch in pdf_health.CJK.findall(chunk)):
                out.append((m.start(), chunk))
                if len(out) >= limit:
                    break
        pos = m.end()
    return out


def validate(sentence: str, bad: str, good: str) -> bool:
    """只接受「错字确实在本句里 + 错字不常用 + 正字常用 + 单字替换」。"""
    is_common, _ = pdf_health._common_char_probe()
    if len(bad) != 1 or len(good) != 1:
        return False
    if bad not in sentence:
        return False
    if not pdf_health.CJK.fullmatch(bad) or not pdf_health.CJK.fullmatch(good):
        return False
    return (not is_common(bad)) and is_common(good)


def apply_changes(sentence: str, pairs: list[tuple[str, str]]) -> tuple[str, list[dict[str, str]]]:
    fixed = sentence
    applied: list[dict[str, str]] = []
    for bad, good in pairs:
        if not validate(sentence, bad, good):
            continue
        fixed = fixed.replace(bad, good)
        applied.append({"from": bad, "to": good})
    return fixed, applied


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--material", type=int, required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--limit", type=int, default=120)
    ap.add_argument("--sleep", type=float, default=0.2)
    ap.add_argument("--out", default="/tmp/llm_fix_pairs.jsonl", help="逐条落盘，进程被杀也不丢进度")
    args = ap.parse_args()

    async with async_session_maker() as db:
        material = await db.scalar(select(Material).where(Material.id == args.material))
        if material is None or not material.content:
            print("material not found or empty")
            return 2
        provider = await AIProviderFactory.create_provider(
            db=db, user_id=int(material.user_id)
        )
        content = material.content
        targets = find_sentences(content, args.limit)
        print(f"material {args.material}: 命中残字句 {len(targets)} 条（上限 {args.limit}）")

        accepted: list[tuple[str, str, list[dict[str, str]], str]] = []
        for idx, (start, sentence) in enumerate(targets, 1):
            try:
                raw = await provider.chat(
                    messages=[{"role": "user", "content": sentence}],
                    system_prompt=SYSTEM,
                    temperature=0.0,
                )
            except Exception as exc:
                print(f"[{idx}] LLM 失败: {str(exc)[:120]}")
                continue
            try:
                m = re.search(r"\{.*\}", raw, re.S)
                data = json.loads(m.group(0)) if m else {}
                pairs = [
                    (str(c.get("bad", "")), str(c.get("good", "")))
                    for c in (data.get("changes") or [])
                    if isinstance(c, dict)
                ]
            except Exception:
                pairs = []
            fixed, changes = apply_changes(sentence, pairs)
            if not changes:
                continue
            accepted.append((sentence, fixed, changes, start))
            if args.out:
                with open(args.out, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"start": start, "from": sentence, "to": fixed,
                                         "changes": changes}, ensure_ascii=False) + "\n")
            icon = " ".join(f"{c['from']}→{c['to']}" for c in changes)
            print(f"[{idx}] {icon}\n     原: {sentence.strip()[:80]}\n     改: {fixed.strip()[:80]}")
            await asyncio.sleep(args.sleep)

        total_changes = sum(len(c) for _, _, c, _ in accepted)
        print(f"\n接受 {len(accepted)} 句 / {total_changes} 处，拒绝 {len(targets) - len(accepted)} 句")

        if not args.apply:
            print("dry run（--apply 才写库）")
            return 0
        if not accepted:
            return 0

        new_content = content
        for original, fixed, _, _ in sorted(accepted, key=lambda x: -x[3]):
            new_content = new_content.replace(original, fixed, 1)
        material.content = new_content  # ORM 写同步刷新 content_hash
        await RetrievalProjectionService(db).prepare_refresh(
            material, user_id=int(material.user_id)
        )
        await db.commit()
        after = pdf_health.analyze_text(material.content)
        print(
            f"已写库：坏字 {after['rare_chars']} 个 / {after['rare_hits']} 次 / "
            f"{after['rare_ratio']:.3%}；投影置 pending"
        )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
