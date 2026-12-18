#!/usr/bin/env python3
"""
Fast local verification script for Maieutor.
Runs relevant tests based on changed files.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Set, Tuple, Optional


ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
FRONTEND_DIR = ROOT / "frontend"

# Guard tests that are always run if they exist
GUARD_TESTS = [
    "tests/test_api_contract_boundary.py",
    "tests/test_transaction_ownership_architecture.py",
    "tests/test_api_datetime_contract.py",
    "tests/test_utc_contract.py",
]

# Test file to exclude (per requirements)
EXCLUDED_TEST = "tests/test_lesson_tutor.py"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fast local verification for Maieutor",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--base",
        default="HEAD",
        help="Git base ref for diff (default: HEAD)",
    )
    parser.add_argument(
        "--paths",
        action="append",
        default=[],
        help="Comma-separated list of changed paths (can be repeated)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print selected tests and commands without executing",
    )
    parser.add_argument(
        "--no-frontend",
        action="store_true",
        help="Disable frontend type checking",
    )
    parser.add_argument(
        "--frontend",
        action="store_true",
        help="Force frontend type checking",
    )
    return parser.parse_args()


def validate_paths(paths: List[str], repo_root: Path) -> List[Path]:
    """Validate paths are within repo and reasonable."""
    validated = []
    for p in paths:
        path = Path(p)
        # Reject absolute paths
        if path.is_absolute():
            raise ValueError(f"Absolute paths not allowed: {p}")
        # Reject paths with ..
        if ".." in path.parts:
            raise ValueError(f"Path traversal not allowed: {p}")
        # Resolve relative to repo root
        full_path = (repo_root / path).resolve()
        # Ensure it's within repo
        try:
            full_path.relative_to(repo_root.resolve())
        except ValueError:
            raise ValueError(f"Path outside repository: {p}")
        validated.append(path)
    return validated


def get_git_changes(base: str, repo_root: Path) -> Set[Path]:
    """Get changed files from git status and git diff."""
    changes = set()

    # git status --porcelain (includes untracked/modified)
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        )
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            # Format: XY PATH (where XY are status codes)
            # Handle renames: "R  old -> new"
            parts = line.split(maxsplit=1)
            if len(parts) >= 2:
                path_str = parts[1]
                # Handle rename notation
                if " -> " in path_str:
                    path_str = path_str.split(" -> ")[-1]
                changes.add(Path(path_str))
    except subprocess.CalledProcessError:
        pass

    # git diff --name-only <base>
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", base],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        )
        for line in result.stdout.strip().split("\n"):
            if line:
                changes.add(Path(line))
    except subprocess.CalledProcessError:
        pass

    return changes


def collect_changes(args: argparse.Namespace) -> Set[Path]:
    """Collect all changed paths from args or git."""
    if args.paths:
        # Parse comma-separated paths from --paths (can be repeated)
        all_paths = []
        for p in args.paths:
            all_paths.extend(p.split(","))
        return set(validate_paths(all_paths, ROOT))
    else:
        return get_git_changes(args.base, ROOT)


def find_backend_test_files() -> List[Path]:
    """Find all backend test files."""
    test_dir = BACKEND_DIR / "tests"
    if not test_dir.exists():
        return []
    return sorted(test_dir.glob("test_*.py"))


def match_test_for_module(module_path: Path, test_files: List[Path]) -> List[Path]:
    """
    Match a backend/app/**/*.py file to test files by name fragments.
    e.g., routers/anki.py -> test_*anki*
          services/teaching_pack_service.py -> test_*teaching_pack*
    """
    matched = []
    # Get the stem (filename without extension)
    stem = module_path.stem
    # Remove _service suffix if present
    if stem.endswith("_service"):
        stem = stem[:-8]
    # Also try parent directory name as fragment
    fragments = [stem]
    # Router modules are often plural while their test file is singular.
    if len(stem) > 3 and stem.endswith("s"):
        fragments.append(stem[:-1])
    if module_path.parent.name not in ("app", "services", "routers", "models", "schemas"):
        fragments.append(module_path.parent.name)

    for test_file in test_files:
        test_name = test_file.stem  # e.g., test_anki
        for frag in fragments:
            if frag in test_name:
                matched.append(test_file)
                break
    return matched


def select_backend_tests(changed_paths: Set[Path], test_files: List[Path]) -> Tuple[List[Path], List[str]]:
    """
    Select backend tests based on changed files.
    Returns (selected_test_files, warnings).
    """
    selected = set()
    warnings = []

    # Always include guard tests if they exist
    for guard in GUARD_TESTS:
        guard_path = BACKEND_DIR / guard
        if guard_path.exists():
            selected.add(guard_path)
        # Don't warn if guard test doesn't exist - per requirements

    # Track which app files we've processed
    processed_app_files = set()

    for path in changed_paths:
        # Skip invalid/empty paths
        if not path.parts:
            continue
        # backend/app/**/*.py
        if path.parts[0] == "backend" and len(path.parts) >= 3 and path.parts[1] == "app" and path.suffix == ".py":
            if path in processed_app_files:
                continue
            processed_app_files.add(path)
            # Convert to path relative to backend/ by stripping 'backend/' prefix
            rel_path = Path(*path.parts[1:])
            matched = match_test_for_module(rel_path, test_files)
            if matched:
                selected.update(matched)
            else:
                warnings.append(f"No test match for {rel_path} (only guard tests will run)")

        # backend/alembic/versions/
        elif path.parts[0] == "backend" and len(path.parts) >= 3 and path.parts[1] == "alembic" and path.parts[2] == "versions":
            version_test = BACKEND_DIR / "tests" / "test_version_management.py"
            if version_test.exists():
                selected.add(version_test)
            warnings.append(f"Migration file changed: {path} - manual review of migration chain required")

        # backend/tests/test_x.py itself
        elif path.parts[0] == "backend" and path.parts[1] == "tests" and path.name.startswith("test_") and path.suffix == ".py":
            # Exclude test_lesson_tutor.py if it's the one being changed
            if path.name != EXCLUDED_TEST:
                # Strip 'backend/' prefix
                rel_path = Path(*path.parts[1:])
                test_path = BACKEND_DIR / rel_path
                if test_path.exists():
                    selected.add(test_path)

    # Remove excluded test if present
    excluded_path = BACKEND_DIR / EXCLUDED_TEST
    selected.discard(excluded_path)

    # Sort by name for deterministic output
    return sorted(selected), warnings


def should_run_frontend(changed_paths: Set[Path], args: argparse.Namespace) -> bool:
    """Determine if frontend checks should run."""
    if args.no_frontend:
        return False
    if args.frontend:
        return True
    # Default: run if any change in frontend/src/
    for path in changed_paths:
        if not path.parts:
            continue
        if path.parts[0] == "frontend" and len(path.parts) >= 2 and path.parts[1] == "src":
            return True
    return False


def get_python_executable() -> str:
    """Get the python executable to use for backend tests."""
    venv_python = Path("/root/.venvs/maieutor-m1/bin/python")
    if venv_python.exists():
        return str(venv_python)
    return sys.executable


def run_command(cmd: List[str], cwd: Path, dry_run: bool = False) -> Tuple[int, float]:
    """Run a command and return (exit_code, duration)."""
    if dry_run:
        print(f"  [DRY-RUN] cd {cwd} && {' '.join(cmd)}")
        return 0, 0.0

    print(f"  Running: cd {cwd} && {' '.join(cmd)}")
    start = time.time()
    result = subprocess.run(cmd, cwd=cwd)
    duration = time.time() - start
    return result.returncode, duration


def main() -> int:
    args = parse_args()

    print("=== Maieutor Fast Verification ===")
    print(f"Repo root: {ROOT}")

    # Collect changes
    try:
        changes = collect_changes(args)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    print(f"Changed files ({len(changes)}):")
    for c in sorted(changes):
        print(f"  {c}")

    if not changes:
        print("No changes detected. Running guard tests only.")

    # Find all backend test files
    backend_test_files = find_backend_test_files()

    # Select backend tests
    selected_tests, warnings = select_backend_tests(changes, backend_test_files)

    # Determine frontend
    run_frontend = should_run_frontend(changes, args)

    # Print summary
    print("\n=== Test Selection ===")
    print(f"Backend tests selected ({len(selected_tests)}):")
    for t in selected_tests:
        rel = t.relative_to(BACKEND_DIR)
        print(f"  {rel}")

    if warnings:
        print("\nWarnings:")
        for w in warnings:
            print(f"  WARNING: {w}")

    print(f"\nFrontend check: {'enabled' if run_frontend else 'disabled'}")

    if args.dry_run:
        print("\n=== DRY RUN - Commands that would be executed ===")
        # Backend commands
        if selected_tests:
            python_exe = get_python_executable()
            test_paths = [str(t.relative_to(BACKEND_DIR)) for t in selected_tests]
            cmd = [python_exe, "-m", "pytest", "-q", "-p", "no:cacheprovider"] + test_paths
            print(f"Backend: cd {BACKEND_DIR} && {' '.join(cmd)}")
        else:
            print("Backend: (no tests selected)")

        # Frontend command
        if run_frontend:
            node_modules = FRONTEND_DIR / "node_modules"
            if node_modules.exists():
                print(f"Frontend: cd {FRONTEND_DIR} && npx tsc --noEmit")
            else:
                print(f"Frontend: cd {FRONTEND_DIR} && npx tsc --noEmit (SKIPPED: node_modules not found)")
        else:
            print("Frontend: (disabled)")

        print("\nDry run complete. Exiting with code 0.")
        return 0

    # Execute tests
    print("\n=== Execution ===")
    overall_start = time.time()
    exit_code = 0

    # Backend tests
    if selected_tests:
        python_exe = get_python_executable()
        test_paths = [str(t.relative_to(BACKEND_DIR)) for t in selected_tests]
        cmd = [python_exe, "-m", "pytest", "-q", "-p", "no:cacheprovider"] + test_paths
        code, duration = run_command(cmd, BACKEND_DIR)
        print(f"  Backend tests: exit={code}, duration={duration:.1f}s")
        if code != 0:
            exit_code = code
    else:
        print("  Backend tests: (none selected)")

    # Frontend type check
    if run_frontend:
        node_modules = FRONTEND_DIR / "node_modules"
        if node_modules.exists():
            cmd = ["npx", "tsc", "--noEmit"]
            code, duration = run_command(cmd, FRONTEND_DIR)
            print(f"  Frontend tsc: exit={code}, duration={duration:.1f}s")
            if code != 0:
                exit_code = code
        else:
            print(f"  Frontend tsc: SKIPPED (node_modules not found)")
            if args.frontend:
                print("  WARNING: --frontend forced but node_modules missing")
                exit_code = 1

    total_duration = time.time() - overall_start

    # Final summary
    print("\n=== Summary ===")
    print(f"Changed files: {len(changes)}")
    print(f"Backend tests run: {len(selected_tests)}")
    print(f"Frontend check: {'run' if run_frontend else 'skipped'}")
    print(f"Total duration: {total_duration:.1f}s")
    print(f"Exit code: {exit_code}")

    return exit_code


if __name__ == "__main__":
    sys.exit(main())