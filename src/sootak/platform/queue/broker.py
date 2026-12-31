from taskiq import SimpleRetryMiddleware
from taskiq_aio_pika import AioPikaBroker
from taskiq_aio_pika.queue import Queue

from sootak.common.config import get_settings
from sootak.platform.metrics.store import get_metrics_store
from sootak.platform.queue.observability import QueueObservabilityMiddleware


settings = get_settings()
broker = AioPikaBroker(settings.rabbitmq_url, qos=settings.queue_broker_qos)

# Retry + dead-letter observability (Req 11.2).
#
# ``AioPikaBroker`` already declares every task queue with an
# ``x-dead-letter-routing-key`` pointing at its ``taskiq.dead_letter`` queue, but
# taskiq *acks* a message even after a failed execution, so on its own a poison
# message is never retried and never dead-lettered — it is silently dropped.
#
# ``SimpleRetryMiddleware`` retries tasks that carry the ``retry_on_error`` /
# ``max_retries`` labels (this codebase sets them on the billing/payment and
# transcription tasks, wiring the previously-dead ``*_retry_max`` config knobs).
# ``QueueObservabilityMiddleware`` counts processed/failed/retried/dead-lettered
# outcomes and, once retries are exhausted, publishes the poison message to the
# dead-letter queue so it is retained with an emitted metric.
broker.add_middlewares(
    QueueObservabilityMiddleware(metrics_store=get_metrics_store()),
    SimpleRetryMiddleware(default_retry_count=3),
)
broker.with_queue(Queue(name=settings.queue_name_prepare, routing_key=settings.queue_name_prepare))
broker.with_queue(Queue(name=settings.queue_name_chunk, routing_key=settings.queue_name_chunk))
broker.with_queue(
    Queue(name=settings.queue_name_cleanup, routing_key=settings.queue_name_cleanup)
)
broker.with_queue(
    Queue(
        name=settings.queue_name_adapter_bale_orchestrate,
        routing_key=settings.queue_name_adapter_bale_orchestrate,
    )
)
broker.with_queue(
    Queue(
        name=settings.queue_name_adapter_bale_delivery,
        routing_key=settings.queue_name_adapter_bale_delivery,
    )
)
broker.with_queue(
    Queue(
        name=settings.queue_name_adapter_bale_media_ingest,
        routing_key=settings.queue_name_adapter_bale_media_ingest,
    )
)
broker.with_queue(
    Queue(
        name=settings.queue_name_adapter_telegram_orchestrate,
        routing_key=settings.queue_name_adapter_telegram_orchestrate,
    )
)
broker.with_queue(
    Queue(
        name=settings.queue_name_adapter_telegram_delivery,
        routing_key=settings.queue_name_adapter_telegram_delivery,
    )
)
broker.with_queue(
    Queue(
        name=settings.queue_name_adapter_telegram_media_ingest,
        routing_key=settings.queue_name_adapter_telegram_media_ingest,
    )
)
broker.with_queue(
    Queue(
        name=settings.queue_name_intelligence_run,
        routing_key=settings.queue_name_intelligence_run,
    )
)
broker.with_queue(
    Queue(
        name=settings.queue_name_billing_notifications,
        routing_key=settings.queue_name_billing_notifications,
    )
)
# Cron/maintenance jobs (credit/subscription expiry, payment reconciliation,
# auth-token cleanup). Every task published by the taskiq scheduler MUST carry
# an explicit ``queue_name`` label: with more than one declared queue the
# AioPikaBroker routes solely by that label, and a missing label publishes with
# routing key "" which no queue is bound to — RabbitMQ silently drops it.
broker.with_queue(
    Queue(name=settings.queue_name_maintenance, routing_key=settings.queue_name_maintenance)
)
