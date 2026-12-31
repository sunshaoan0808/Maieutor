"""A loopback-only QA server with a fixture clock for the scheduled retest."""
from datetime import timedelta
import os
from pathlib import Path
import sys

import uvicorn

work = Path(sys.argv[1]).resolve()
if (work.parent != Path("/tmp") or not work.name.startswith("mnemox-v21-browser-")
        or os.environ.get("ENVIRONMENT") != "test"
        or os.environ.get("DATABASE_URL") != f"sqlite+aiosqlite:///{work}/browser.db"):
    raise SystemExit("Requires the disposable browser fixture")

from app.services import learning_focus_service, outcome_service, task_completion, outcome_attempt_service
from app.utils.utc import utc_today, utc_now_db

clock = work / "elapsed-days"
clock.write_text("0")


def elapsed():
    return timedelta(days=int(clock.read_text()))


outcome_service.utc_today = lambda: utc_today() + elapsed()
learning_focus_service.utc_now_db = lambda: utc_now_db() + elapsed()
task_completion.utc_now_db = lambda: utc_now_db() + elapsed()
outcome_attempt_service.utc_now_db = lambda: utc_now_db() + elapsed()
uvicorn.run("app.main:app", host="127.0.0.1", port=int(sys.argv[2]))
