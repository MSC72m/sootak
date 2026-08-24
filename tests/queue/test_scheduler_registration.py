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


def _introspect_routing() -> dict:
    """Load the real broker in a subprocess and return task/queue wiring."""
    code = (
        "import json\n"
        "import sootak.platform.queue.scheduler as s\n"
        "broker = s.scheduler.broker\n"
        "tasks = broker.get_all_tasks()\n"
        "queues = [q.name for q in broker._task_queues]\n"
        "routing = {\n"
        "    name: {\n"
        "        'queue_name': task.labels.get('queue_name'),\n"
        "        'scheduled': bool(task.labels.get('schedule')),\n"
        "    }\n"
        "    for name, task in tasks.items()\n"
        "}\n"
        "print(json.dumps({'queues': queues, 'tasks': routing}))\n"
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


def test_labeled_tasks_route_to_a_declared_queue() -> None:
    """Regression: unroutable tasks are SILENTLY DROPPED by RabbitMQ.

    With more than one declared queue, AioPikaBroker routes each message solely
    by the ``queue_name`` label; a missing/unknown label publishes with routing
    key "" on a topic exchange, which no queue is bound to. This silently
    dropped every cron job (payment reconciliation, credit expiry, ...) at
    publish time while logs showed nothing.

    Non-cron pipeline tasks are routed by explicit ``labels={"queue_name":
    ...}`` supplied per-publish by ``QueuePublisher`` — they legitimately carry
    no task-level label, so only labeled tasks are checked here.
    """
    data = _introspect_routing()
    declared = set(data["queues"])
    problems = [
        f"{name}: queue_name={info['queue_name']!r} not declared "
        f"(declared: {sorted(declared)})"
        for name, info in data["tasks"].items()
        if info["queue_name"] is not None and info["queue_name"] not in declared
    ]
    assert not problems, "unroutable registered tasks:\n" + "\n".join(problems)


def test_all_cron_jobs_carry_an_explicit_queue_label() -> None:
    """Every scheduler-discovered job must be explicitly routed."""
    data = _introspect_routing()
    unlabeled = sorted(
        name for name, info in data["tasks"].items() if info["scheduled"]
        and not info["queue_name"]
    )
    assert not unlabeled, f"scheduled tasks without a queue_name label: {unlabeled}"


def test_publisher_queue_names_are_declared() -> None:
    """Every queue QueuePublisher can target must be declared on the broker.

    Regression: ``publish_usage_event`` targeted ``q.billing.usage``, which was
    never declared — messages vanished even though publishing "succeeded".
    """
    code = (
        "import json\n"
        "from sootak.common.config import get_settings\n"
        "import sootak.platform.queue.scheduler as s\n"
        "broker = s.scheduler.broker\n"
        "declared = {q.name for q in broker._task_queues}\n"
        "settings = get_settings()\n"
        "configured = {\n"
        "    v for k, v in vars(settings).items()\n"
        "    if k.startswith('queue_name_') and isinstance(v, str)\n"
        "}\n"
        "print(json.dumps({'declared': sorted(declared), 'configured': sorted(configured)}))\n"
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
    data = json.loads(result.stdout.strip().splitlines()[-1])
    undeclared = set(data["configured"]) - set(data["declared"])
    assert not undeclared, (
        f"QueuePublisher targets queues never declared on the broker: "
        f"{sorted(undeclared)}"
    )


def test_every_message_type_has_a_registered_consumer() -> None:
    """Regression: a publisher task name without a registered consumer loses work.

    ``billing.usage_event.v1`` was published against a handler that was never
    registered as a ``@broker.task``.
    """
    code = (
        "import json\n"
        "from sootak.platform.queue.contracts import MessageType\n"
        "import sootak.platform.queue.scheduler as s\n"
        "tasks = set(s.scheduler.broker.get_all_tasks())\n"
        "types = [m.value for m in MessageType]\n"
        "print(json.dumps({'tasks': sorted(tasks), 'types': types}))\n"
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
    data = json.loads(result.stdout.strip().splitlines()[-1])
    orphan_types = set(data["types"]) - set(data["tasks"])
    assert not orphan_types, (
        f"MessageType values with no registered consumer task: {sorted(orphan_types)}"
    )
