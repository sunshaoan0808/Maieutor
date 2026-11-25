"""Never keep a 15-day-old dump just because fewer than 14 dumps exist."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/prune_backups.sh"


class BackupRetentionAgeTests(unittest.TestCase):
    def test_actual_creation_age_is_enforced_even_when_mtime_refreshed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            now = datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc)
            def create(age):
                t = now - timedelta(days=age)
                dump = root / f"mnemox-postgres-{t.strftime('%Y%m%dT%H%M%SZ')}.dump"
                for part in (dump, Path(str(dump)+".metadata.json"), Path(str(dump)+".sha256")):
                    part.write_bytes(b"test only")
                    os.utime(part, (now.timestamp(), now.timestamp()))
                return dump
            old = create(30)
            fresh = create(6)
            stale_partial = root / (
                f"mnemox-postgres-{(now-timedelta(days=20)).strftime('%Y%m%dT%H%M%SZ')}.dump.partial"
            )
            stale_partial.write_text("old partial test")
            untouched = root / "do-not-delete.txt"
            untouched.write_text("leave")
            result = subprocess.run(
                ["bash", str(SCRIPT), str(root), "14", "14"],
                env={**os.environ, "MNEMOX_BACKUP_NOW_EPOCH": str(int(now.timestamp()))},
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(old.exists())
            self.assertFalse(Path(str(old)+".sha256").exists())
            self.assertFalse(Path(str(old)+".metadata.json").exists())
            self.assertFalse(stale_partial.exists())
            self.assertTrue(fresh.exists())
            self.assertTrue(untouched.exists())

    def test_expired_partial_or_incomplete_bundles_are_scrubbed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "mnemox-postgres-20260901T120000Z.dump").write_text("not complete")
            result = subprocess.run(
                ["bash", str(SCRIPT), str(root), "14", "14"],
                env={**os.environ, "MNEMOX_BACKUP_NOW_EPOCH": "1791980000"},
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Removed expired incomplete backup", result.stderr)
            self.assertFalse((root / "mnemox-postgres-20260901T120000Z.dump").exists())
