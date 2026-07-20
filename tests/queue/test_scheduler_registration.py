"""Scheduler wiring tests (Req 11 / audit G1).

The audit found that the billing ``scheduled_jobs`` were defined but never
registered with any scheduler, so credit-expiration, subscription-expiration,
expiration-warning, and token-cleanup jobs never ran in production. Task 8 wired
the credit-expiration job; Task 22 completes the rest.

The root ``tests/conftest.py`` replaces ``sootak.platform.queue.broker`` with a
mock (no RabbitMQ in unit tests), which would hide the real task registrations.
These tests therefore introspect the *real* modules in a clean subprocess so the
assertions reflect production wiring, not the test double.
"""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


pytestmark = pytest.mark.integration

_REPO_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_SCHEDULED_TASKS = {
    "billing.expire_credits",
    "billing.expire_subscriptions",
    "billing.expiration_warnings",
    "auth.cleanup_expired_tokens",
}


def _introspect_scheduler() -> dict:
    """Load the real scheduler in a subprocess and return its wiring as JSON."""
    code = (
        "import asyncio, json\n"
        "import sootak.platform.queue.scheduler as s\n"
        "tasks = s.scheduler.broker.get_all_tasks()\n"
        "names = ['billing.expire_credits','billing.expire_subscriptions',"
        "'billing.expiration_warnings','auth.cleanup_expired_tokens']\n"
        "labels = {n: (tasks[n].labels.get('schedule') if n in tasks else None) for n in names}\n"
        "async def _src():\n"
        "    (source,) = s.scheduler.sources\n"
        "    await source.startup()\n"
        "    scheds = await source.get_schedules()\n"
        "    return sorted({sc.task_name for sc in scheds})\n"
        "discovered = asyncio.run(_src())\n"
        "print(json.dumps({'labels': labels, 'discovered': discovered}, default=str))\n"
    )
    env = {**os.environ, "APP_ENV": "test"}
    src_path = str(_REPO_ROOT / "src")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_path}{os.pathsep}{existing}" if existing else src_path
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, f"subprocess failed:\n{result.stderr}"
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_scheduler_registers_all_scheduled_jobs() -> None:
    data = _introspect_scheduler()
    labels = data["labels"]

    for task_name in EXPECTED_SCHEDULED_TASKS:
        schedule = labels.get(task_name)
        assert schedule, f"scheduled task {task_name!r} not registered with a cron"
        assert schedule[0].get("cron"), f"task {task_name!r} schedule missing cron"


def test_scheduler_source_discovers_all_cron_schedules() -> None:
    data = _introspect_scheduler()
    discovered = set(data["discovered"])
    missing = EXPECTED_SCHEDULED_TASKS - discovered
    assert not missing, f"schedule source did not surface: {missing}"
