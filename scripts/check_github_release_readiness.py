#!/usr/bin/env python3
"""Read-only public release gate; intentionally fails closed.

Usage: python3 scripts/check_github_release_readiness.py
Outputs JSON with no credentials. It does NOT push, commit, change visibility,
scan by itself, or assert historical secrets are clean.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def command(*args: str, timeout: int = 15) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, cwd=ROOT, text=True, capture_output=True,
        timeout=timeout, check=False,
    )


def main() -> None:
    issues: list[str] = []
    local = command("git", "rev-parse", "HEAD")
    local_sha = local.stdout.strip() if local.returncode == 0 else None
    worktree = command("git", "status", "--porcelain=v1")
    status_count = len(worktree.stdout.splitlines()) if worktree.returncode == 0 else -1
    if status_count != 0:
        issues.append("uncommitted_changes_require_curated_commits")

    remote = command("git", "ls-remote", "origin", "refs/heads/main", timeout=25)
    remote_sha = remote.stdout.split()[0] if remote.returncode == 0 and remote.stdout.split() else None
    if remote_sha is None:
        issues.append("remote_branch_could_not_be_verified")
    elif local_sha != remote_sha:
        issues.append("local_and_remote_main_are_not_at_the_same_commit")

    env_ignored = command("git", "check-ignore", "-q", ".env").returncode == 0
    backups_ignored = command("git", "check-ignore", "-q", "backups/release.dump").returncode == 0
    if not env_ignored or not backups_ignored:
        issues.append("secrets_or_backups_may_be_tracked")

    license_present = (ROOT / "LICENSE").is_file()
    readme_present = (ROOT / "README.md").is_file()
    if not license_present or not readme_present:
        issues.append("public_readme_or_license_missing")

    github_secret_scan_workflow = (ROOT / ".github/workflows/secret-scan.yml").is_file()
    if not github_secret_scan_workflow:
        issues.append("github_secret_scan_workflow_missing")

    # Presence of a scanner is NOT evidence that all past commits were scanned.
    history_scan_report = ROOT / "docs/security/release-history-gitleaks-verified.json"
    history_scan_verified = False  # Must be separately signed off after reviewing findings.
    if not history_scan_verified:
        issues.append("full_git_history_secret_audit_not_signed_off")

    # Running Docker image source differs from local HEAD; explicit audit must
    # reconstruct current source in a clean, reviewable release branch.
    source_parity_verified = False
    if not source_parity_verified:
        issues.append("production_source_and_release_commit_parity_not_signed_off")

    report = {
        "status": "GO" if not issues else "NO_GO",
        "git_local_head": local_sha,
        "git_remote_main_head": remote_sha,
        "worktree_changes": status_count,
        "env_ignored": env_ignored,
        "backups_ignored": backups_ignored,
        "license_present": license_present,
        "readme_present": readme_present,
        "github_secret_scan_workflow_present": github_secret_scan_workflow,
        "local_gitleaks_binary_present": shutil.which("gitleaks") is not None,
        "full_git_history_secret_audit_signed_off": history_scan_verified,
        "production_source_parity_signed_off": source_parity_verified,
        "blocking_issues": issues,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
