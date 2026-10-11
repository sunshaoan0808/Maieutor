"""Versioned human-labelled RAG evaluation contracts and evidence-level metrics."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvalDocument(Strict):
    id: str = Field(min_length=1)
    title: str
    content: str = Field(min_length=1)
    version: str = Field(min_length=1)
    source: str = Field(min_length=1)


class EvidenceLabel(Strict):
    document_id: str
    quote: str = Field(min_length=1)
    grade: int = Field(default=3, ge=1, le=3)


class EvalCase(Strict):
    id: str
    query: str = Field(min_length=1)
    split: Literal["dev", "test"]
    split_group: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    answerable: bool
    evidence: list[EvidenceLabel] = Field(default_factory=list)
    required_points: list[str] = Field(default_factory=list)
    forbidden_claims: list[str] = Field(default_factory=list)
    reference_answer: str = ""


class QualityDataset(Strict):
    schema_version: Literal[1] = 1
    name: str
    provenance: Literal["synthetic", "authorized_real"]
    query_provenance: Literal["unverified", "ai_generated", "real_user", "mixed"] = "unverified"
    annotation_author: str = Field(min_length=1)
    annotation_status: Literal["unverified", "ai_draft", "human_reviewed"] = "unverified"
    annotation_reviewer: str = ""
    documents: list[EvalDocument] = Field(min_length=1)
    cases: list[EvalCase] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_labels(self):
        if self.annotation_status == "human_reviewed" and not self.annotation_reviewer.strip():
            raise ValueError("human_reviewed_labels_require_named_reviewer")
        docs = {d.id: d for d in self.documents}
        if len(docs) != len(self.documents) or len({c.id for c in self.cases}) != len(self.cases):
            raise ValueError("duplicate_document_or_case_id")
        groups, document_splits = defaultdict(set), defaultdict(set)
        for case in self.cases:
            groups[case.split_group].add(case.split)
            if case.answerable != bool(case.evidence):
                raise ValueError("answerable_cases_require_evidence; unanswerable_cases_must_not_have_evidence")
            if len({(e.document_id, e.quote) for e in case.evidence}) != len(case.evidence):
                raise ValueError("duplicate_evidence_label")
            for label in case.evidence:
                if label.document_id not in docs or label.quote not in docs[label.document_id].content:
                    raise ValueError("evidence_quote_missing_from_document")
                document_splits[label.document_id].add(case.split)
        if any(len(splits) > 1 for splits in [*groups.values(), *document_splits.values()]):
            raise ValueError("dev_test_source_overlap")
        return self

    def fingerprint(self):
        raw = json.dumps(self.model_dump(), ensure_ascii=False, sort_keys=True).encode()
        return hashlib.sha256(raw).hexdigest()


def _normalize(text):
    return re.sub(r"\s+", "", text)


def evidence_metrics(case: EvalCase, retrieved: list[dict], *, reference_chunks=None):
    """A document hit is insufficient: its returned text must contain the gold evidence.

    Null denominators remain null. No-answer cases never get free Recall=1.
    """
    if not case.answerable:
        return {"recall_at_5": None, "recall_at_10": None, "mrr": None,
            "ndcg_at_10": None, "retrieved_count": len(retrieved)}
    retrieved = list({hit["id"]: hit for hit in retrieved}.values())
    matches = []
    for hit in retrieved:
        matches.append({i for i, e in enumerate(case.evidence)
            if hit["document_id"] == e.document_id and _normalize(e.quote) in _normalize(hit["text"])})
    def covered(k):
        return set().union(*matches[:k]) if matches[:k] else set()
    # NDCG needs all relevant chunks, including those missed by this retriever.
    # Its ideal ranking must never be derived from only the returned results.
    ndcg = None
    if reference_chunks is not None:
        grades = {hit["id"]: max([e.grade for e in case.evidence if hit["document_id"] == e.document_id
            and _normalize(e.quote) in _normalize(hit["text"])] or [0]) for hit in reference_chunks}
        ideal = sorted(grades.values(), reverse=True)[:10]
        ideal_dcg = sum((2 ** grade - 1) / math.log2(i + 2) for i, grade in enumerate(ideal))
        dcg = sum((2 ** grades.get(hit["id"], 0) - 1) / math.log2(i + 2) for i, hit in enumerate(retrieved[:10]))
        ndcg = dcg / ideal_dcg if ideal_dcg else 0.0
    first = next((i + 1 for i, labels in enumerate(matches) if labels), None)
    return {"recall_at_5": len(covered(5)) / len(case.evidence),
        "recall_at_10": len(covered(10)) / len(case.evidence), "mrr": 1 / first if first else 0,
        "ndcg_at_10": ndcg, "retrieved_count": len(retrieved)}


REVIEW_FIELDS = ("correctness", "completeness", "faithfulness", "citation_support",
    "citation_coverage", "answer_relevance", "uncertainty_handling")


def review_template():
    return {"reviewer": "", "scores": {key: None for key in REVIEW_FIELDS}, "notes": ""}


def validate_reviews(cases):
    for row in cases:
        review = row.get("human_review") or {}
        scores = review.get("scores") or {}
        supplied = [scores.get(key) for key in REVIEW_FIELDS if scores.get(key) is not None]
        if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not 0 <= v <= 1 for v in supplied):
            raise ValueError("review_scores_must_be_0_to_1_or_null")
        if supplied and (not str(review.get("reviewer") or "").strip() or row.get("answer_status") != "generated"):
            raise ValueError("answer_scores_require_a_reviewer_and_a_generated_answer")


def summarize(cases):
    validate_reviews(cases)
    groups = defaultdict(list)
    for row in cases:
        groups["all"].append(row)
        groups["split:" + row["split"]].append(row)
        for tag in row.get("tags", []):
            groups["tag:" + tag].append(row)
    summary = {}
    for name, rows in groups.items():
        metrics = {}
        for key in ("recall_at_5", "recall_at_10", "mrr", "ndcg_at_10"):
            values = [r["retrieval_metrics"][key] for r in rows if r.get("retrieval_metrics", {}).get(key) is not None]
            metrics[key] = sum(values) / len(values) if values else None
        latencies = sorted(r["retrieval_ms"] for r in rows if "retrieval_ms" in r)
        metrics["retrieval_p95_ms"] = latencies[math.ceil(len(latencies) * .95) - 1] if latencies else None
        metrics["cases"] = len(rows)
        metrics["no_answer_cases"] = sum(not r["answerable"] for r in rows)
        metrics["answer_scores"] = {}
        for key in REVIEW_FIELDS:
            values = [r.get("human_review", {}).get("scores", {}).get(key) for r in rows]
            values = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1]
            metrics["answer_scores"][key] = {"mean": sum(values) / len(values) if values else None, "reviewed": len(values)}
        summary[name] = metrics
    return summary
