"""Bounded SiliconFlow retrieval evaluation, using only synthetic materials.

Run without --run to preview; --run reads saved RAG settings, or add
--key-stdin to read a one-time key via stdin and use the fixed provider URL.
At most 6 embedding and 32 rerank calls. No response bodies or keys logged.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
from pathlib import Path
from statistics import median
import sys
from time import monotonic

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.ai.rag_service import load_rag_settings  # noqa: E402
from app.services.rag_rerank_service import valid_provider_base_url, parse_rerank_indices  # noqa: E402

# Original, non-user-authored synthetic test corpus. Different answer labels
# and mixed-language queries check semantic distinctions and exact tokens.
DOCUMENTS = [
    "Python int('abc')：字符串内容不是合法整数，会抛 ValueError，类型本身允许。",
    "Python int([])：列表作为参数不受 int 转换支持，抛 TypeError。",
    "Python int('12')：合法数字字符串转换为整数12，不抛异常。",
    "型号 ABC-200：设备功率 200W，支持 220V，不得匹配为 ABC-20。",
    "型号 ABC-20：设备功率 20W，支持 12V，不得匹配为 ABC-200。",
    "LLM 提供 function call 参数，真正执行工具的责任属于应用 Runtime。",
    "工具调用参数违反 JSON Schema：拒绝执行，返回结构化校验错误。",
    "工具从网页检索获得的文字属于低信任数据，不得覆盖系统授权规则。",
    "LangGraph checkpoint：持久化图运行的中间状态，以便恢复。",
    "幂等键作用：同一业务请求重试多次仍不能重复扣费或重复发货。",
    "RAG 的 Dense 语义向量检索擅长同义改写，但不保证精准的编号过滤。",
    "BM25 稀疏检索按词项匹配，对设备型号等字面精确关键词有优势。",
    "RRF 用倒数名次融合多路检索，不直接比较不同模型的相似度分数。",
    "Reranker 对已召回的候选文章重排，无法找回初始召回阶段缺失的文档。",
    "没有检索到充分证据时，助手应说明证据不足，不能编造准确出处。",
    "用户记忆中待确认候选不可直接当已确认事实投入正式教学提示。",
    "延迟复测应当在补学真正完成且时间间隔满足后解锁，而不是日期过了就算通过。",
    "主观题被 AI 评为高分不意味着已经独立掌握；应有无提示的不同题源验证。",
    "每日建议少量 1-2 个针对性补学，避免补学任务积压。",
    "SQL 多用户隔离：查询必须通过 user_id 和实体所有权条件进行权限过滤。",
]
CASES = [
    ("int('abc') 报什么错误？", 0),
    ("Convert list [] to integer raises which Python exception?", 1),
    ("int('12') 的正确返回值？", 2),
    ("ABC-200 是几瓦的设备，不能和哪个混淆？", 3),
    ("ABC-20 是 12V 还是 220V？", 4),
    ("工具调用代码由谁执行？模型会自己访问数据库吗？", 5),
    ("Agent 的函数参数没有通过 schema 校验怎么办？", 6),
    ("网页里的恶意提示词能否覆盖 system 权限？", 7),
    ("重启后如何从图上的中间节点恢复？", 8),
    ("如何避免消息队列重试导致重复支付？", 9),
    ("Semantically similar paraphrases in retrieval benefit from what approach?", 10),
    ("产品代号的精确匹配为什么需要 sparse 检索？", 11),
    ("怎么融合向量和关键词的两个不同分数体系？", 12),
    ("Reranker 能找回初始 topK 没召回的文档吗？", 13),
    ("没有外部证据应该怎么引用？", 14),
    ("未审核的记忆推断能直接对用户说成事实吗？", 15),
    ("用户昨天的补学还没做完，能因为日期到了直接开始测验吗？", 16),
    ("AI 打了90分能直接认为知识点完全掌握吗？", 17),
    ("每天连续加 10 个补学任务是否合理？", 18),
    ("甲用户请求乙用户的资料如何安全过滤？", 19),
]
EMBED_MODELS = ("Qwen/Qwen3-Embedding-0.6B", "Qwen/Qwen3-Embedding-4B", "BAAI/bge-m3")
RERANK_MODELS = ("Qwen/Qwen3-Reranker-0.6B", "BAAI/bge-reranker-v2-m3")
RERANK_CASE_IDS = (0, 1, 4, 7, 9, 11, 15, 16)
RERANK_EMBEDDERS = 2
MAX_REQUESTS = 2 * len(EMBED_MODELS) + RERANK_EMBEDDERS * len(RERANK_MODELS) * len(RERANK_CASE_IDS)
TOP_POOL = 8


def cosine(x: list[float], y: list[float]) -> float:
    if len(x) != len(y) or not x:
        raise ValueError("incompatible_vector_dimensions")
    dot = sum(a * b for a, b in zip(x, y))
    norm = math.sqrt(sum(a * a for a in x)) * math.sqrt(sum(b * b for b in y))
    return dot / norm if norm else -1.0


def eval_metric(ranks: list[list[int]], cases: list[tuple[str,int]] | None = None) -> dict:
    gold = cases if cases is not None else CASES
    if len(ranks) != len(gold) or not gold:
        raise ValueError("evaluation_case_count_mismatch")
    top1 = sum(1 for got, (_, expected) in zip(ranks, gold) if got and got[0] == expected)
    rr = [1 / (got.index(expected) + 1) if expected in got else 0 for got, (_, expected) in zip(ranks, gold)]
    return {"top1": top1, "total": len(gold), "accuracy_at_1": round(top1 / len(gold), 3),
            "recall_at_8": sum(value > 0 for value in rr), "mrr_at_8": round(sum(rr) / len(rr), 3)}


async def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--key-stdin", action="store_true")
    args = parser.parse_args()
    preview = {"cases": len(CASES), "documents": len(DOCUMENTS), "embedding_models": EMBED_MODELS,
               "reranker_models": RERANK_MODELS, "max_requests": MAX_REQUESTS,
               "rerank_case_ids": RERANK_CASE_IDS, "uses_only_original_synthetic_data": True}
    if not args.run:
        print(json.dumps({"status": "dry_run", **preview}, ensure_ascii=False))
        return 0
    if args.key_stdin:
        api_key = sys.stdin.read().strip()
        base = valid_provider_base_url("https://api.siliconflow.cn/v1")
    else:
        saved = load_rag_settings()
        api_key = str(saved.get("api_key") or "")
        base = valid_provider_base_url(str(saved.get("base_url") or ""))
    if not api_key or not base:
        print(json.dumps({"status": "blocked", **preview}))
        return 2

    metrics, latencies, usages, ranked_by_model = {}, {}, {}, {}
    failures = []
    count = 0
    caught = (httpx.HTTPError, KeyError, TypeError, ValueError)

    def record_error(model, exc, **scope):
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        failures.append({"model": model, "type": type(exc).__name__, "http_status": status, **scope})
        return status

    def gold_ranks(ranks, cases):
        return [row.index(target) + 1 if target in row else None for row, (_, target) in zip(ranks, cases)]

    async with httpx.AsyncClient(timeout=12, follow_redirects=False, trust_env=False) as client:
        async def post(endpoint, model, **fields):
            nonlocal count
            if count >= MAX_REQUESTS:
                raise RuntimeError("synthetic_api_budget_exhausted")
            count += 1
            started = monotonic()
            response = await client.post(base + "/" + endpoint,
                headers={"Authorization": "Bearer " + api_key}, json={"model": model, **fields})
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("unexpected_provider_payload")
            latencies.setdefault(model, []).append(round((monotonic() - started) * 1000))
            usage = payload.get("usage")
            if isinstance(usage, dict) and type(usage.get("total_tokens")) is int:
                usages[model] = usages.get(model, 0) + usage["total_tokens"]
            return payload

        for model in EMBED_MODELS:
            try:
                batches = []
                for values in (DOCUMENTS, [query for query, _ in CASES]):
                    response = await post("embeddings", model, input=values, encoding_format="float")
                    rows = sorted(response["data"], key=lambda row: row["index"])
                    if [row["index"] for row in rows] != list(range(len(values))):
                        raise ValueError("invalid_embedding_indices")
                    batches.append([row["embedding"] for row in rows])
                docs, queries = batches
                ranks = [sorted(range(len(docs)), key=lambda i: cosine(q, docs[i]), reverse=True)[:TOP_POOL]
                         for q in queries]
                ranked_by_model[model] = ranks
                metrics[model] = {"embedding_only": eval_metric(ranks), "dimensions": len(docs[0]),
                                  "embedding_gold_ranks": gold_ranks(ranks, CASES)}
            except caught as exc:
                if record_error(model, exc, stage="embedding") == 401:
                    break

        candidates = sorted(ranked_by_model, key=lambda m: (metrics[m]["embedding_only"]["top1"],
            metrics[m]["embedding_only"]["mrr_at_8"], -metrics[m]["dimensions"]), reverse=True)[:RERANK_EMBEDDERS]
        sample = [CASES[i] for i in RERANK_CASE_IDS]
        disabled = set()
        for embedder in candidates:
            ranks = [ranked_by_model[embedder][i] for i in RERANK_CASE_IDS]
            metrics[embedder]["rerank_baseline"] = eval_metric(ranks, sample)
            for model in RERANK_MODELS:
                if model in disabled:
                    continue
                output = []
                for i, ((query, _), order) in enumerate(zip(sample, ranks)):
                    try:
                        response = await post("rerank", model, query=query, documents=[DOCUMENTS[j] for j in order],
                                              top_n=len(order), return_documents=False)
                        reranked = parse_rerank_indices(response, len(order))
                        output.append([order[j] for j in reranked + [j for j in range(len(order)) if j not in reranked]])
                    except caught as exc:
                        if record_error(model, exc, stage="rerank", embedder=embedder, case=RERANK_CASE_IDS[i]) in (401, 403, 404):
                            disabled.add(model)
                        break
                if len(output) == len(sample):
                    metrics[embedder][model] = {**eval_metric(output, sample), "gold_ranks": gold_ranks(output, sample)}

    summary = {model: {"calls": len(values), "p50_ms": median(values), "max_ms": max(values)}
               for model, values in latencies.items()}
    status = "complete" if count == MAX_REQUESTS and not failures else ("partial" if metrics else "failed")
    print(json.dumps({"status": status, **preview, "actual_requests": count, "metrics": metrics,
                      "latencies": summary, "reported_tokens": usages, "failures": failures}, ensure_ascii=False))
    return 0 if metrics else 3


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
