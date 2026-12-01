from prometheus_client import Gauge, Histogram
from sqlalchemy import func, select

from ragforge.db.models import Job
from ragforge.db.session import SessionLocal

INGESTION_DURATION = Histogram("ragforge_ingestion_duration_seconds", "Ingestion attempt duration")
QUERY_LATENCY = Histogram("ragforge_query_latency_seconds", "End-to-end query duration")


def queue_size() -> int:
    with SessionLocal() as db:
        return int(db.scalar(select(func.count(Job.id))) or 0)


QUEUE_DEPTH = Gauge("ragforge_queue_depth", "Outstanding ingestion jobs, including retries")
QUEUE_DEPTH.set_function(queue_size)
