"""Celery worker and periodic PostgreSQL invoice outbox sweep."""

from celery import Celery

from app.config import Settings

settings = Settings()

celery_app = Celery(
    "core_accounting",
    broker=settings.REDIS_URL,
    include=["app.tasks.invoice_batches"],
    backend=settings.REDIS_URL,
)
celery_app.conf.update(
    broker_connection_retry_on_startup=True,
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "dispatch-invoice-jobs": {
            "task": "invoices.dispatch", "schedule": 5.0, "options": {"expires": 15},
        },
    },
    worker_hijack_root_logger=False,
)

# `celery -A app.tasks` looks up an attribute named app.
app = celery_app
