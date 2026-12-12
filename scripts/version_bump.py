#!/usr/bin/env python3
"""统一版本号管理：读、校验、递增。

单一事实源是 ``backend/app/__init__.py`` 的 ``__version__``；本脚本负责把它同步到
所有需要版本号的位置，并生成发布清单 / 发布说明 / CHANGELOG 条目。

用法::

    python3 scripts/version_bump.py show                 # 打印所有位置的版本与一致性
    python3 scripts/version_bump.py check                # 调用 release_preflight 校验
    python3 scripts/version_bump.py bump patch            # 2.2.0 -> 2.2.1
    python3 scripts/version_bump.py bump minor --notes "…"
    python3 scripts/version_bump.py bump patch --notes-from-commits
    python3 scripts/version_bump.py bump 2.4.0 --dry-run

bump 会同步写入：

- backend/app/__init__.py ``__version__``
- backend/app/config.py ``APP_VERSION``
- .env.example ``APP_VERSION``
- frontend/package.json 及其 package-lock.json（根 + packages[""]）
- desktop/package.json 及其 package-lock.json（存在时）
- release-manifest/latest.json（latest_version / release_page / downloads / published_at）
- release-notes-v<ver>.md（不存在时按模板生成）
- CHANGELOG.md（顶部插入条目）

写完会跑一遍 ``scripts/release_preflight.py --release`` 自检。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)$")
CST = timezone(timedelta(hours=8))
DEFAULT_REPO = "sunshaoan0808/Maieutor"
RELEASE_COMMIT_PREFIX = "chore(release)"
MAX_NOTES_COMMITS = 3
MAX_NOTES_LENGTH = 120

# 版本号所在位置：(相对路径, 正则, 标签)
TEXT_LOCATIONS = [
    ("backend/app/__init__.py", r'^(__version__\s*=\s*)"[^"]+"', "backend/app/__init__.py __version__"),
    ("backend/app/config.py", r'^(\s*APP_VERSION:\s*str\s*=\s*)"[^"]+"', "backend/app/config.py APP_VERSION"),
    (".env.example", r"^(APP_VERSION=)\S+", ".env.example APP_VERSION"),
]


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class _FileChange:
    """一次待落盘的改动，读写都只在内存里完成。"""

    def __init__(self, path: Path, action: str, before: str | None, after: str) -> None:
        self.path = path
        self.action = action
        self.before = before
        self.after = after

    @property
    def bytes_before(self) -> int:
        return 0 if self.before is None else len(self.before.encode("utf-8"))

    @property
    def bytes_after(self) -> int:
        return len(self.after.encode("utf-8"))

    def summary(self) -> dict[str, object]:
        return {
            "path": _rel(self.path),
            "action": self.action,
            "bytes_before": self.bytes_before,
            "bytes_after": self.bytes_after,
        }

    def write(self) -> None:
        self.path.write_text(self.after, encoding="utf-8")


def current_version() -> str:
    text = (ROOT / "backend/app/__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise SystemExit("backend/app/__init__.py 里找不到 __version__")
    return match.group(1)


def collect() -> dict[str, str]:
    versions: dict[str, str] = {"backend_package": current_version()}
    for rel, pattern, label in TEXT_LOCATIONS[1:]:
        text = (ROOT / rel).read_text(encoding="utf-8")
        match = re.search(pattern, text, re.MULTILINE)
        versions[label] = match.group(0).split("=")[-1].strip().strip('"') if match else "<missing>"
    for name in ("frontend", "desktop"):
        pkg_path = ROOT / name / "package.json"
        if not pkg_path.is_file():
            versions[f"{name}_package"] = "<missing>"
            continue
        versions[f"{name}_package"] = str(_read_json(pkg_path).get("version") or "<missing>")
        lock_path = ROOT / name / "package-lock.json"
        if lock_path.is_file():
            lock = _read_json(lock_path)
            versions[f"{name}_lock"] = str(lock.get("version") or "<missing>")
            versions[f"{name}_lock_root"] = str((lock.get("packages") or {}).get("", {}).get("version") or "<missing>")
    manifest_path = ROOT / "release-manifest/latest.json"
    if manifest_path.is_file():
        versions["release_manifest"] = str(_read_json(manifest_path).get("latest_version") or "<missing>")
    return versions


def next_version(current: str, target: str) -> str:
    if SEMVER.fullmatch(target):
        return target
    match = SEMVER.fullmatch(current)
    if not match:
        raise SystemExit(f"当前版本 {current!r} 不是 X.Y.Z 形式，无法按 {target} 递增")
    major, minor, patch = (int(match.group(k)) for k in ("major", "minor", "patch"))
    if target == "major":
        return f"{major + 1}.0.0"
    if target == "minor":
        return f"{major}.{minor + 1}.0"
    if target == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise SystemExit("target 只接受 major / minor / patch / X.Y.Z")


def _text_change(path: Path, pattern: str, replacement: str) -> _FileChange | None:
    before = path.read_text(encoding="utf-8")
    after, count = re.subn(pattern, replacement, before, count=1, flags=re.MULTILINE)
    if not count:
        return None
    return _FileChange(path, "modify", before, after)


def _json_version_change(
    path: Path, version: str, lock: bool
) -> tuple[_FileChange | None, list[str]]:
    if not path.is_file():
        return None, []
    before = path.read_text(encoding="utf-8")
    data = json.loads(before)
    changed = []
    if data.get("version") != version:
        data["version"] = version
        changed.append(_rel(path))
    if lock:
        packages = data.get("packages") or {}
        if "" in packages and packages[""].get("version") != version:
            packages[""].setdefault("version", version)
            packages[""]["version"] = version
            changed.append(f"{_rel(path)} packages['']")
    if not changed:
        return None, []
    after = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    return _FileChange(path, "modify", before, after), changed


def _git_text(args: list[str]) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"git {' '.join(args)} failed")
    return result.stdout


def _previous_release_commit(version: str) -> str:
    tag = f"v{version}"
    try:
        _git_text(["rev-parse", "--verify", f"{tag}^{{commit}}"])
        return tag
    except Exception:
        pass
    try:
        commit = _git_text(
            ["log", "-1", "--format=%H", "--grep", f"chore(release): {version}"]
        ).strip()
        if commit:
            return commit
    except Exception:
        pass
    commit = _git_text(
        ["log", "-1", "--format=%H", "--", "backend/app/__init__.py"]
    ).strip()
    if not commit:
        raise RuntimeError("找不到上一个版本提交")
    return commit


def release_notes_from_commits(version: str, fallback: str) -> str:
    try:
        base = _previous_release_commit(version)
        raw = _git_text(["log", "--no-merges", "--pretty=%s", f"{base}..HEAD"])
    except Exception:
        return fallback

    subjects = [line.strip() for line in raw.splitlines() if line.strip()]
    subjects = [subject for subject in subjects if not subject.startswith(RELEASE_COMMIT_PREFIX)]
    if not subjects:
        return fallback

    summary = "；".join(subjects[:MAX_NOTES_COMMITS])
    if len(summary) > MAX_NOTES_LENGTH:
        summary = summary[: MAX_NOTES_LENGTH - 1] + "…"
    return summary


def bump(
    target: str,
    notes: str | None,
    repo: str,
    dry_run: bool,
    notes_from_commits: bool = False,
) -> str | dict[str, object]:
    old = current_version()
    new = next_version(old, target)
    if new == old:
        raise SystemExit(f"新版本与当前版本相同：{old}")
    changed: list[str] = []
    changes: list[_FileChange] = []

    for rel, pattern, label in TEXT_LOCATIONS:
        path = ROOT / rel
        # 保留原来的 key 写法，只换值
        text = path.read_text(encoding="utf-8")
        match = re.search(pattern, text, re.MULTILINE)
        if not match:
            raise SystemExit(f"找不到 {label}")
        prefix = match.group(1)
        if rel.endswith(".py"):
            replacement = f'{prefix}"{new}"'
        else:
            replacement = f"{prefix}{new}"
        change = _text_change(path, pattern, replacement)
        if change:
            changes.append(change)
            changed.append(label)

    for rel, lock in (
        ("frontend/package.json", False),
        ("frontend/package-lock.json", True),
        ("desktop/package.json", False),
        ("desktop/package-lock.json", True),
    ):
        change, labels = _json_version_change(ROOT / rel, new, lock=lock)
        if change:
            changes.append(change)
            changed += labels

    now = datetime.now(CST).replace(microsecond=0).isoformat()
    manifest_path = ROOT / "release-manifest/latest.json"
    manifest_before = manifest_path.read_text(encoding="utf-8") if manifest_path.is_file() else None
    manifest = json.loads(manifest_before) if manifest_before is not None else {}
    if notes_from_commits:
        notes = release_notes_from_commits(old, str(manifest.get("release_notes") or ""))
    tag = f"v{new}"
    installer = f"Maieutor-Setup-{new}.exe"
    manifest.update(
        {
            "latest_version": new,
            "release_notes": notes or manifest.get("release_notes", ""),
            "release_page": f"https://github.com/{repo}/releases/tag/{tag}",
            "published_at": now,
            "downloads": {"windows": f"https://github.com/{repo}/releases/download/{tag}/{installer}"},
        }
    )
    changes.append(
        _FileChange(
            manifest_path,
            "modify" if manifest_before is not None else "create",
            manifest_before,
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        )
    )
    changed.append("release-manifest/latest.json")

    notes_path = ROOT / f"release-notes-v{new}.md"
    if not notes_path.is_file():
        body = notes or f"## 启问 Maieutor {tag}\n\n（在此补充本次发布内容）\n"
        changes.append(
            _FileChange(
                notes_path,
                "create",
                None,
                f"# 启问 Maieutor {tag} 发布说明\n\n"
                f"- 版本：`{new}`\n"
                f"- 安装包：`{installer}`\n"
                f"- 发布时间：{now}\n\n"
                f"## 更新内容\n\n{body}\n",
            )
        )
        changed.append(notes_path.name)

    changelog = ROOT / "CHANGELOG.md"
    header = "# 更新日志\n\n格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循语义化版本。\n"
    date = datetime.now(CST).date().isoformat()
    entry = f"\n## [{new}] - {date}\n\n"
    entry += (notes or "- （待补充）") + "\n"
    if changelog.is_file():
        before = changelog.read_text(encoding="utf-8")
        if f"## [{new}]" in before:
            raise SystemExit(f"CHANGELOG.md 里已有 [{new}] 条目")
        marker = before.find("\n## [")
        text = (before[:marker] + entry + before[marker:]) if marker >= 0 else (before.rstrip() + "\n" + entry)
        changes.append(_FileChange(changelog, "modify", before, text))
    else:
        changes.append(_FileChange(changelog, "create", None, header + entry))
    changed.append("CHANGELOG.md")

    if dry_run:
        result: dict[str, object] = {
            "dry_run": True,
            "old": old,
            "new": new,
            "would_change": changed,
            "files": [change.summary() for change in changes],
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return result

    for change in changes:
        change.write()
    print(json.dumps({"ok": True, "old": old, "new": new, "changed": changed}, ensure_ascii=False, indent=2))
    return new


def check() -> int:
    cmd = [sys.executable, str(ROOT / "scripts/release_preflight.py"), "--reject-reused-tag"]
    result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return result.returncode


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show", help="打印各位置版本号并标注一致性")
    sub.add_parser("check", help="跑 release_preflight 校验（含清单/发布说明）")
    bump_cmd = sub.add_parser("bump", help="递增版本号并同步所有位置")
    bump_cmd.add_argument("target", help="major / minor / patch / X.Y.Z")
    bump_cmd.add_argument("--notes", help="本次发布说明（同时写入清单、发布说明、CHANGELOG）")
    bump_cmd.add_argument("--notes-file", type=Path, help="从文件读取发布说明，避免 shell 转义")
    bump_cmd.add_argument("--notes-from-commits", action="store_true", help="从上一个版本提交之后的 git 提交主题生成发布说明")
    bump_cmd.add_argument("--repo", default=DEFAULT_REPO, help=f"发布仓库，默认 {DEFAULT_REPO}")
    bump_cmd.add_argument("--dry-run", action="store_true", help="只打印将改动的位置，不落盘")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.command == "show":
        versions = collect()
        baseline = versions["backend_package"]
        mismatches = {k: v for k, v in versions.items() if v != baseline}
        print(json.dumps({"version": baseline, "consistent": not mismatches, "locations": versions}, ensure_ascii=False, indent=2))
        return 0 if not mismatches else 1
    if args.command == "check":
        return check()
    if args.command == "bump":
        notes = args.notes
        if args.notes_file:
            notes = args.notes_file.read_text(encoding="utf-8").strip()
        bump(args.target, notes, args.repo, args.dry_run, args.notes_from_commits)
        if not args.dry_run:
            return check()
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
