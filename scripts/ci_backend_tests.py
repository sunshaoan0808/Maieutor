#!/usr/bin/env python3
"""Conservative change scoping and exhaustive, deterministic pytest file shards."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys


def backend_needed(paths: list[str], event: str) -> bool:
    if event not in {"pull_request", "push"}:
        return True
    prefixes = ("backend/", "scripts/", "integrations/", ".github/workflows/")
    global_files = {"pyproject.toml", "pytest.ini", "tox.ini", "setup.cfg", ".python-version"}
    return any(
        path.startswith(prefixes)
        or path.startswith(("docker-compose", ".env"))
        or path in global_files
        for path in paths
    )


def shard_for_node(node_id: str, count: int) -> int:
    if count < 1:
        raise ValueError("shard count must be positive")
    # Keep a file's fixtures and all its parametrized cases on the same runner.
    filename = node_id.partition("::")[0]
    return int(hashlib.sha256(filename.encode("utf-8")).hexdigest(), 16) % count


class TestShard:
    def __init__(self, shard: int, count: int):
        if not 0 <= shard < count:
            raise ValueError("shard must be within [0, count)")
        self.shard = shard
        self.count = count

    def pytest_collection_modifyitems(self, config, items):
        total = len(items)
        selected, others = [], []
        for item in items:
            target = selected if shard_for_node(item.nodeid, self.count) == self.shard else others
            target.append(item)
        config.hook.pytest_deselected(items=others)
        items[:] = selected
        print(
            f"\nBackend shard {self.shard + 1}/{self.count}: "
            f"{len(selected)} of {total} collected tests; every file belongs to exactly one shard.",
            flush=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    scope = actions.add_parser("scope")
    scope.add_argument("range")
    scope.add_argument("event")
    run = actions.add_parser("run")
    run.add_argument("--shard", type=int, required=True)
    run.add_argument("--count", type=int, required=True)
    args, pytest_args = parser.parse_known_args()
    if args.action == "scope":
        if pytest_args:
            parser.error("unexpected scope arguments")
        names = subprocess.check_output(
            ["git", "diff", "--name-only", "-z", args.range],
        ).decode().split("\0")
        needed = str(backend_needed([name for name in names if name], args.event)).lower()
        print(f"Backend-affecting changes: {needed}")
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            output.write(f"needed={needed}\n")
        return 0

    # Match ``python -m pytest``: executing a script in ../scripts otherwise
    # puts only that directory, rather than the backend CWD, on sys.path.
    sys.path.insert(0, str(Path.cwd()))
    import pytest

    plugin = TestShard(args.shard, args.count)
    return pytest.main(
        ["-q", "--tb=short", "-x", "--durations=25", "-o", "faulthandler_timeout=120", *pytest_args],
        plugins=[plugin],
    )


if __name__ == "__main__":
    sys.exit(main())
