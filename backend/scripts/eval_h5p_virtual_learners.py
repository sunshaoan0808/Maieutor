#!/usr/bin/env python3
"""用 OpenAI-compatible 网关跑离线合成学习者 H5P 评测。

用法：
  python backend/scripts/eval_h5p_virtual_learners.py \
    --package /tmp/package.json \
    --chapter-file /tmp/chapter.txt \
    --base-url http://127.0.0.1:9527/v1 \
    --model z-ai/glm-5.3-flash \
    --json-out /tmp/h5p_eval.json

API Key 从环境变量 H5P_EVAL_API_KEY(或 MAIEUTOR_EVAL_API_KEY)读取，不落盘。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.h5p_quality import H5PQualityError, validate_generated_question_set  # noqa: E402
from app.services.h5p_virtual_learner_eval import report_to_markdown, run_eval  # noqa: E402


def _load_content(path: Path) -> tuple[dict, dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and isinstance(payload.get("content"), dict):
        return payload["content"], payload
    if isinstance(payload, dict) and isinstance(payload.get("questions"), list):
        return payload, payload
    raise SystemExit(f"{path} 不是可识别的 H5P 包/QuestionSet JSON")


def _make_asker(base_url: str, api_key: str, model: str, timeout: float):
    import httpx

    async def ask(system: str, user: str) -> str:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                base_url.rstrip("/") + "/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    "temperature": 0.2,
                    "max_tokens": 1800,
                },
            )
            response.raise_for_status()
            data = response.json()
            return str(data["choices"][0]["message"]["content"])

    return ask


async def main() -> int:
    parser = argparse.ArgumentParser(description="H5P 合成学习者离线评测")
    parser.add_argument("--package", required=True, help="H5P 包详情 JSON 或 QuestionSet content JSON")
    parser.add_argument("--chapter-file", default="", help="章节正文纯文本文件（供半懂/已掌握学习者阅读）")
    parser.add_argument("--chapter-title", default="", help="章节标题")
    parser.add_argument("--base-url", default=os.environ.get("MAIEUTOR_EVAL_BASE_URL", "http://127.0.0.1:9527/v1"))
    parser.add_argument("--model", default=os.environ.get("MAIEUTOR_EVAL_MODEL", "z-ai/glm-5.3-flash"))
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--json-out", default="", help="完整 JSON 报告输出路径")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--skip-quality-check", action="store_true")
    args = parser.parse_args()

    content, package = _load_content(Path(args.package))
    chapter_title = args.chapter_title or str(package.get("title") or package.get("chapter_title") or "")
    chapter_text = Path(args.chapter_file).read_text(encoding="utf-8") if args.chapter_file else ""

    if not args.skip_quality_check:
        try:
            validate_generated_question_set(content)
        except H5PQualityError as exc:
            print(f"警告：题集未通过当前质量校验（仍继续评测）：{exc}", file=sys.stderr)

    api_key = os.environ.get("H5P_EVAL_API_KEY") or os.environ.get("MAIEUTOR_EVAL_API_KEY") or ""
    if not api_key:
        print("警告：未设置 H5P_EVAL_API_KEY，按无鉴权网关请求。", file=sys.stderr)

    ask = _make_asker(args.base_url, api_key, args.model, args.timeout)
    report = await run_eval(
        content,
        chapter_text,
        ask,
        model=args.model,
        chapter_title=chapter_title,
    )
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(report_to_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
