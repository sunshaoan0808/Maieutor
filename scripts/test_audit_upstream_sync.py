#!/usr/bin/env python3
"""Unit tests for scripts/audit_upstream_sync.py using a tiny throwaway repo."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit_upstream_sync.py"


class UpstreamSyncAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="upstream-sync-audit-")
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "tester")
        self.git("config", "user.email", "tester@example.com")

        files = {
            "a.txt": "base a",
            "b.txt": "base b",
            "c.txt": "base c",
            "d.txt": "base d",
            "gone.txt": "base gone",
            "modgone.txt": "base modgone",
        }
        self.write(files)
        self.commit_all("base")
        base = self.rev("HEAD")

        self.write({"b.txt": "fork b", "c.txt": "fork c", "d.txt": "fork d", "modgone.txt": "fork modgone"})
        self.commit_all("fork edits")
        self.fork_base = self.rev("HEAD")

        self.git("checkout", "-q", "-b", "upstream", base)
        self.write({"a.txt": "upstream a", "b.txt": "upstream b", "c.txt": "upstream c", "d.txt": "upstream d"})
        self.write({"new.txt": "upstream added"})
        (self.repo / "gone.txt").unlink()
        (self.repo / "modgone.txt").unlink()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "upstream edits")
        self.upstream = self.rev("HEAD")

        self.git("checkout", "-q", "-b", "merge-result", self.fork_base)
        self.write({"a.txt": "upstream a", "c.txt": "merged c", "d.txt": "upstream d"})
        (self.repo / "modgone.txt").unlink()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "merge result")
        self.merge = self.rev("HEAD")

    def git(self, *args: str) -> str:
        result = subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True, check=True)
        return result.stdout.strip()

    def rev(self, ref: str) -> str:
        return self.git("rev-parse", ref)

    def write(self, files: dict[str, str]) -> None:
        for name, content in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

    def commit_all(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def audit(self, merge: str | None = None, extra: list[str] | None = None) -> tuple[int, dict]:
        command = [
            sys.executable, str(SCRIPT),
            "--repo", str(self.repo),
            "--merge", merge or self.merge,
            "--ours-base", self.fork_base,
            "--upstream", self.upstream,
            "--base", self.base,
            "--json",
        ]
        if extra:
            command.extend(extra)
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertNotIn("Traceback", result.stderr)
        return result.returncode, json.loads(result.stdout)

    @property
    def base(self) -> str:
        return self.rev("upstream~1")

    def test_detects_dropped_upstream_and_fork_changes(self):
        code, report = self.audit()
        self.assertEqual(code, 1)
        self.assertEqual(report["counts"]["critical"], 4)
        self.assertEqual(report["counts"]["manual_review"], 2)
        self.assertEqual(report["counts"]["conflict_markers"], 0)

        critical = {item["path"]: item["code"] for item in report["critical"]}
        self.assertEqual(critical["b.txt"], "UPSTREAM_CHANGE_DROPPED")
        self.assertEqual(critical["new.txt"], "UPSTREAM_ADDITION_MISSING")
        self.assertEqual(critical["gone.txt"], "UPSTREAM_DELETION_DROPPED")
        self.assertEqual(critical["modgone.txt"], "FORK_CHANGES_LOST_WITH_UPSTREAM_DELETION")

        manual = {item["path"]: item["code"] for item in report["manual_review"]}
        self.assertEqual(manual["c.txt"], "MERGED_BOTH")
        self.assertEqual(manual["d.txt"], "FORK_EDITS_SUPERSEDED")
        self.assertEqual(report["ok"][0]["path"], "a.txt")

    def test_policy_downgrades_allowlisted_critical_finding(self):
        policy = self.repo / "policy.json"
        policy.write_text(json.dumps({
            "allowed": [{"path": "b.txt", "reason": "fork owns this file"}]
        }), encoding="utf-8")
        code, report = self.audit(extra=["--policy", str(policy)])
        self.assertEqual(code, 1)
        self.assertEqual(report["counts"]["critical"], 3)
        self.assertEqual(report["counts"]["allowed"], 1)
        self.assertEqual(report["allowed"][0]["path"], "b.txt")
        self.assertIn("fork owns this file", report["allowed"][0]["policy_reason"])

    def test_flags_conflict_markers_in_code_tree(self):
        self.write({"backend/app/conflict.py": "x = 1\n<<<<<<< HEAD\ny = 2\n=======\ny = 3\n>>>>>>> upstream\n"})
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "conflict marker")
        code, report = self.audit(merge="HEAD")
        self.assertEqual(code, 1)
        self.assertGreaterEqual(report["counts"]["conflict_markers"], 1)


if __name__ == "__main__":
    unittest.main()
