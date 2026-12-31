"""Taskiq scheduler wiring for cron-scheduled jobs.

Prior to Task 8 the billing ``scheduled_jobs`` were defined but never registered
with any scheduler, so they never ran. This module provides the missing
scheduler: it imports the worker module (registering every ``@broker.task``,
including the cron-labelled ones) and exposes a :class:`TaskiqScheduler` driven
by :class:`LabelScheduleSource`, which reads the ``schedule`` label from each
registered task.

Run the scheduler process alongside the worker::

    taskiq scheduler sootak.platform.queue.scheduler:scheduler

Task 8 wired the FIFO credit-expiration job (``billing.expire_credits``). Task 22
completes the wiring for the remaining scheduled jobs — subscription expiry
(``billing.expire_subscriptions``), expiration warnings
(``billing.expiration_warnings``), and auth-token cleanup
(``auth.cleanup_expired_tokens``) — plus the docker-compose scheduler service.

The hanging-payment reconciliation job (``billing.reconcile_pending_payments``)
is likewise registered on the shared broker (see ``sootak.platform.queue.worker``)
and is therefore discovered here by :class:`LabelScheduleSource` and fired on its
``billing_reconcile_pending_cron`` schedule (every ~5 min) so no payment is ever
left stranded in INITIATED/PENDING.
"""

from taskiq import TaskiqScheduler
from taskiq.schedule_sources import LabelScheduleSource

from sootak.platform.queue.broker import broker

# Importing the worker module registers all broker tasks — including the
# cron-labelled ``scheduled_*`` tasks — so the scheduler can discover them.
import sootak.platform.queue.worker  # noqa: F401 - side-effect: registers broker tasks


scheduler = TaskiqScheduler(
    broker=broker,
    sources=[LabelScheduleSource(broker)],
)
