"""Tests for the local demo provisioning script."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

from app.db.models.identity import Department, User
from sqlalchemy import select
from sqlalchemy.orm import Session

# Add scripts directory to path to import run_local_demo
SCRIPTS_DIR = Path(__file__).resolve().parent.parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from run_local_demo import create_demo_engine, seed_demo_environment  # noqa: E402


def test_seed_demo_environment_idempotent() -> None:
    engine = create_demo_engine(":memory:")

    # Initial seed
    seeds_1 = seed_demo_environment(engine)
    assert isinstance(seeds_1["tenant_id"], UUID)
    assert isinstance(seeds_1["actor_id"], UUID)
    assert isinstance(seeds_1["department_id"], UUID)

    # Verify rows in DB
    with Session(engine) as session:
        dept = session.scalar(select(Department).where(Department.id == seeds_1["department_id"]))
        assert dept is not None
        assert dept.tenant_id == seeds_1["tenant_id"]

        user = session.scalar(select(User).where(User.id == seeds_1["actor_id"]))
        assert user is not None
        assert user.tenant_id == seeds_1["tenant_id"]
        assert user.department_id == dept.id

    # Secondary seed (must be strictly idempotent without unique constraint violations)
    seeds_2 = seed_demo_environment(engine)
    assert seeds_1 == seeds_2


def test_run_local_demo_missing_key_fails_closed() -> None:
    script_path = SCRIPTS_DIR / "run_local_demo.py"
    env = dict(os.environ)
    env["LLM_PROVIDER"] = "openai_compatible"
    env.pop("LLM_API_KEY", None)
    env.pop("OPSPILOT_LLM_API_KEY", None)

    proc = subprocess.run(
        [sys.executable, str(script_path)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "Fail-Closed" in proc.stdout or "LLM_API_KEY" in proc.stdout
