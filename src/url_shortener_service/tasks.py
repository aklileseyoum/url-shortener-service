from celery.utils.log import get_task_logger

from src.url_shortener_service.celery_app import celery_app

logger = get_task_logger(__name__)


@celery_app.task
def hello(name: str) -> None:
    logger.info("Hello, %s! The worker is alive.", name)
