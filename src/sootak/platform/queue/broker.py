from taskiq_aio_pika import AioPikaBroker
from taskiq_aio_pika.queue import Queue

from sootak.common.config import get_settings


settings = get_settings()
broker = AioPikaBroker(settings.rabbitmq_url)
broker.with_queue(Queue(name=settings.queue_name_prepare, routing_key=settings.queue_name_prepare))
broker.with_queue(Queue(name=settings.queue_name_chunk, routing_key=settings.queue_name_chunk))
