#!/usr/bin/env python3
"""Audit an upstream merge for silently dropped upstream or fork changes.

After merging upstream into the fork, compare three trees for every file the
upstream changed between the merge base and the upstream tip:

* base:       fork/upstream common ancestor before the merge
* ours_base:  fork tree immediately before the merge
* upstream:   upstream tip being merged
* merge:      tree after the merge (or a later remediation commit)

This catches the expensive failure mode where a conflicted file is resolved by
wholesale ``git checkout --ours`` (upstream change vanishes), and the symmetric
mistake where a clean take from upstream overwrites fork-only customizations.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from fnmatch import fnmatch
from pathlib import Path

POLICY_FILE = Path(__file__).with_name("upstream_sync_policy.json")


@dataclass
class Finding:
    code: str
    severity: str
    path: str
    upstream_status: str
    base_blob: str | None
    ours_blob: str | None
    upstream_blob: str | None
    merged_blob: str | None
    detail: str
    policy_reason: str | None = None


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=False
    )
    if check and result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed ({result.returncode}): {result.stderr.strip()}"
        )
    return result


def rev_parse(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", ref).stdout.strip()


def blob_oid(repo: Path, rev: str, path: str) -> str | None:
    result = git(repo, "rev-parse", "--verify", "-q", f"{rev}:{path}", check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def upstream_changed_files(repo: Path, base: str, upstream: str) -> list[tuple[str, str, str | None]]:
    output = git(repo, "diff", "--name-status", "-z", "-M", base, upstream).stdout
    tokens = output.split("\0")
    entries: list[tuple[str, str, str | None]] = []
    index = 0
    while index < len(tokens) and tokens[index]:
        status = tokens[index]
        index += 1
        if status.startswith(("R", "C")) and index + 1 < len(tokens):
            old_path, new_path = tokens[index], tokens[index + 1]
            index += 2
            entries.append((status, old_path, new_path))
        else:
            path = tokens[index]
            index += 1
            entries.append((status, path, None))
    return entries


def classify(
    status: str,
    path: str,
    base_blob: str | None,
    ours_blob: str | None,
    upstream_blob: str | None,
    merged_blob: str | None,
    is_deletion: bool,
) -> Finding:
    def finding(code: str, severity: str, detail: str) -> Finding:
        return Finding(code, severity, path, status, base_blob, ours_blob, upstream_blob, merged_blob, detail)

    ours_changed = ours_blob != base_blob

    if is_deletion:
        if merged_blob is None:
            if ours_changed:
                return finding("FORK_CHANGES_LOST_WITH_UPSTREAM_DELETION", "critical",
                               "上游删除该文件，合并也删除了它，但 fork 在合并前有改动，这些改动丢失。")
            return finding("UPSTREAM_DELETION_TAKEN", "ok", "合并接受了上游删除。")
        if not ours_changed:
            return finding("UPSTREAM_DELETION_DROPPED", "critical",
                           "上游删除了该文件，但合并后仍保留原样（fork 未改），删除被吞。")
        if merged_blob == ours_blob:
            return finding("DELETION_CONFLICT_FORK_KEPT", "manual",
                           "上游删除、fork 有改动，合并保留 fork 版本；需确认这是有意保留。")
        return finding("DELETION_CONFLICT_MERGED", "manual",
                       "上游删除、fork 有改动，合并结果与双方都不同；需人工确认删除语义。")

    if merged_blob is not None and merged_blob == upstream_blob == ours_blob:
        return finding("CONVERGENT", "ok", "双方改动完全一致。")

    if status.startswith("A") or (base_blob is None and upstream_blob is not None):
        if merged_blob is None:
            return finding("UPSTREAM_ADDITION_MISSING", "critical",
                           "上游新增了该文件，合并结果中却不存在。")
        if merged_blob == upstream_blob:
            if ours_blob is not None and ours_blob != base_blob:
                return finding("FORK_EDITS_SUPERSEDED", "manual",
                               "合并整文件取了上游版本；fork 合并前也改过此文件，请确认 fork 改动已被上游吸收或已过期。")
            return finding("UPSTREAM_ADDITION_TAKEN", "ok", "合并接受了上游新增文件。")
        if ours_blob is not None and merged_blob == ours_blob:
            return finding("UPSTREAM_ADDITION_DROPPED", "critical",
                           "合并保留了 fork 自己的文件，上游新增内容没有进入。")
        return finding("MERGED_BOTH", "manual", "上游新增与 fork 内容合并，两者都不同于结果；需人工审查。")

    if merged_blob is None:
        if ours_blob is None:
            return finding("UPSTREAM_CHANGE_ON_ABSENT_FILE", "manual",
                           "上游改动了该文件，但 fork 合并前已删除且合并后仍不存在；确认是否接受 fork 删除。")
        return finding("UPSTREAM_UPDATE_DELETED_IN_MERGE", "manual",
                       "上游修改了该文件，合并结果删除了它；需人工确认删除冲突。")

    if merged_blob == upstream_blob:
        if ours_changed:
            return finding("FORK_EDITS_SUPERSEDED", "manual",
                           "合并在双方都改过的文件上整文件取了上游版本，fork 改动需确认是否已被上游吸收或已过期。")
        return finding("UPSTREAM_CHANGE_TAKEN", "ok", "fork 未改该文件，合并直接采用上游改动。")

    if ours_blob is not None and merged_blob == ours_blob:
        return finding("UPSTREAM_CHANGE_DROPPED", "critical",
                       "双方都改过该文件，合并结果等于 fork 合并前版本，上游改动完全丢失。")

    return finding("MERGED_BOTH", "manual",
                   "双方都改过该文件，合并结果与双方都不同；请逐个 diff 确认并集。需人工审查。这里只是提示，不代表有问题。")


def load_policy(path: Path | None) -> dict:
    if path is None or not path.exists():
        return {"allowed": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("allowed", [])
    if not isinstance(entries, list):
        raise SystemExit(f"策略文件格式错误：{path} 的 allowed 必须是列表")
    return {"allowed": entries}


def apply_policy(findings: list[Finding], policy: dict) -> None:
    for finding in findings:
        if finding.severity not in {"critical", "manual"}:
            continue
        for entry in policy.get("allowed", []):
            pattern = entry.get("path", "")
            if pattern and fnmatch(finding.path, pattern):
                finding.policy_reason = entry.get("reason", "仓库同步策略豁免")
                finding.severity = "allowed"
                break


def inspect_merge(repo: Path, merge_ref: str, ours_ref: str, upstream_ref: str, base_ref: str, policy: dict | None = None) -> dict:
    merge_sha = rev_parse(repo, merge_ref)
    ours_sha = rev_parse(repo, ours_ref)
    upstream_sha = rev_parse(repo, upstream_ref)
    base_sha = rev_parse(repo, base_ref)
    findings: list[Finding] = []
    for status, path, new_path in upstream_changed_files(repo, base_sha, upstream_sha):
        if new_path is not None:
            findings.append(Finding(
                "UPSTREAM_RENAME", "manual", f"{path} -> {new_path}", status,
                None, blob_oid(repo, ours_sha, path), blob_oid(repo, upstream_sha, new_path),
                blob_oid(repo, merge_sha, new_path),
                "上游重命名文件，请确认新路径已落地且旧路径按预期处理。",
            ))
            path = new_path
        if status.startswith("D"):
            findings.append(classify(
                status, path, blob_oid(repo, base_sha, path), blob_oid(repo, ours_sha, path),
                None, blob_oid(repo, merge_sha, path), True,
            ))
        else:
            findings.append(classify(
                status, path, blob_oid(repo, base_sha, path), blob_oid(repo, ours_sha, path),
                blob_oid(repo, upstream_sha, path), blob_oid(repo, merge_sha, path), False,
            ))

    apply_policy(findings, policy or {"allowed": []})

    conflict_markers: list[str] = []
    for roots in (["backend/app", "backend/tests", "frontend/src"],):
        result = git(repo, "grep", "-n", "-I", "-E", "^<<<<<<<|^>>>>>>>", merge_sha, "--", *roots, check=False)
        conflict_markers.extend(line for line in result.stdout.splitlines() if line)

    critical = [f for f in findings if f.severity == "critical"]
    manual = [f for f in findings if f.severity == "manual"]
    allowed = [f for f in findings if f.severity == "allowed"]
    ok = [f for f in findings if f.severity == "ok"]
    return {
        "refs": {"merge": merge_sha, "ours_base": ours_sha, "upstream": upstream_sha, "base": base_sha},
        "counts": {
            "upstream_changed_files": len(findings),
            "critical": len(critical),
            "manual_review": len(manual),
            "allowed": len(allowed),
            "ok": len(ok),
            "conflict_markers": len(conflict_markers),
        },
        "critical": [asdict(f) for f in critical],
        "manual_review": [asdict(f) for f in manual],
        "allowed": [asdict(f) for f in allowed],
        "ok": [asdict(f) for f in ok],
        "conflict_markers": conflict_markers,
    }


def resolve_refs(repo: Path, merge: str, ours: str | None, upstream: str | None, base: str | None):
    parents = git(repo, "rev-list", "--parents", "-n", "1", merge).stdout.split()[1:]
    if len(parents) >= 2:
        ours = ours or parents[0]
        upstream = upstream or parents[1]
        if base is None:
            result = git(repo, "merge-base", parents[0], parents[1], check=False)
            base = result.stdout.strip() if result.returncode == 0 else None
    if not (ours and upstream and base):
        missing = [name for name, value in (("--ours-base", ours), ("--upstream", upstream), ("--base", base)) if not value]
        raise SystemExit(
            "目标不是双亲合并提交，请显式提供 " + "、".join(missing)
            + "（或用双亲合并提交作为 --merge）。"
        )
    return ours, upstream, base


def print_report(report: dict) -> None:
    refs = report["refs"]
    counts = report["counts"]
    print(f"merge={refs['merge']} ours_base={refs['ours_base']} upstream={refs['upstream']} base={refs['base']}")
    print(f"上游改动文件: {counts['upstream_changed_files']} | 严重: {counts['critical']} | 人工复核: {counts['manual_review']} | 策略豁免: {counts['allowed']} | 通过: {counts['ok']}")
    for title, key in (
        ("严重问题（必须修）", "critical"),
        ("人工复核区（并集结果）", "manual_review"),
        ("策略豁免（fork 自有覆盖）", "allowed"),
        ("通过", "ok"),
    ):
        items = report[key]
        print(f"\n[{title}] {len(items)}")
        for item in items:
            print(f"- {item['code']} {item['path']} ({item['upstream_status']})")
            if item["severity"] == "allowed":
                print(f"  {item['detail']}")
                print(f"  豁免原因：{item['policy_reason']}")
            elif item["severity"] != "ok":
                print(f"  {item['detail']}")
    markers = report["conflict_markers"]
    print(f"\n[冲突标记扫描] {len(markers)}")
    for marker in markers[:20]:
        print("- " + marker)
    if len(markers) > 20:
        print(f"... 另有 {len(markers) - 20} 条")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1], help="仓库根目录")
    parser.add_argument("--merge", default="HEAD", help="合并提交或补救提交，默认 HEAD")
    parser.add_argument("--ours-base", help="合并前 fork 提交；默认取合并提交第一父")
    parser.add_argument("--upstream", help="上游 tip；默认取合并提交第二父")
    parser.add_argument("--base", help="上游上次同步点/三方合并基线；默认取两父 merge-base")
    parser.add_argument("--policy", type=Path, default=POLICY_FILE, help="fork 自有覆盖豁免策略 JSON（默认 scripts/upstream_sync_policy.json）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--strict", action="store_true", help="人工复核项也返回非零")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo = args.repo.resolve()
    ours, upstream, base = resolve_refs(repo, args.merge, args.ours_base, args.upstream, args.base)
    policy_path = args.policy
    if not policy_path.is_absolute():
        policy_path = repo / policy_path
    report = inspect_merge(repo, args.merge, ours, upstream, base, load_policy(policy_path))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_report(report)
    if report["counts"]["critical"] or report["counts"]["conflict_markers"]:
        return 1
    if args.strict and report["counts"]["manual_review"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
