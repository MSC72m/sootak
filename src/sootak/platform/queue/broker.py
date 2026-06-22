from taskiq_aio_pika import AioPikaBroker
from taskiq_aio_pika.queue import Queue

from sootak.common.config import get_settings


settings = get_settings()
broker = AioPikaBroker(settings.rabbitmq_url, qos=settings.queue_broker_qos)
broker.with_queue(Queue(name=settings.queue_name_prepare, routing_key=settings.queue_name_prepare))
broker.with_queue(Queue(name=settings.queue_name_chunk, routing_key=settings.queue_name_chunk))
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
        name=settings.queue_name_intelligence_run,
        routing_key=settings.queue_name_intelligence_run,
    )
)
