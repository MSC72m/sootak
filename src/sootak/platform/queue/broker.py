from taskiq_aio_pika import AioPikaBroker

from sootak.common.config import get_settings


settings = get_settings()
broker = AioPikaBroker(settings.rabbitmq_url)
broker.with_queue(settings.queue_name_prepare)
