import logging
import time
from datetime import UTC, datetime, timedelta

from prometheus_client import start_http_server
from sqlalchemy import select

from ragforge.core.config import get_settings
from ragforge.core.logging import configure_logging
from ragforge.core.metrics import INGESTION_DURATION
from ragforge.db.models import Document, Job
from ragforge.db.session import SessionLocal
from ragforge.ingestion.pipeline import InvalidDocument, ingest

logger = logging.getLogger(__name__)


def run_once() -> bool:
    with SessionLocal.begin() as session:
        claim = (
            select(Job, Document)
            .join(
                Document, (Document.id == Job.document_id) & (Document.tenant_id == Job.tenant_id)
            )
            .where(Job.available_at <= datetime.now(UTC))
            .order_by(Job.available_at, Job.id)
            .limit(1)
            .with_for_update(skip_locked=True, of=(Job, Document))
        )
        row = session.execute(claim).first()
        if row is None:
            return False
        job, document = row._tuple()
        context = {"document_id": str(document.id)}
        with INGESTION_DURATION.time():
            try:
                with session.begin_nested():
                    ingest(session, document)
            except Exception as exc:
                job.attempts += 1
                permanent = isinstance(exc, InvalidDocument)
                # SDK exceptions can include request bodies or credentials.
                document.error = (
                    str(exc) if permanent else f"Ingestion failed ({type(exc).__name__})"
                )
                if permanent or job.attempts >= 4:
                    document.status = "failed"
                    session.delete(job)
                else:
                    backoff = get_settings().job_backoff_seconds * 2 ** (job.attempts - 1)
                    job.available_at = datetime.now(UTC) + timedelta(seconds=backoff)
                logger.warning(document.error, extra=context)
            else:
                session.delete(job)
                logger.info("Document indexed", extra=context)
    return True


def main() -> None:
    configure_logging()
    start_http_server(get_settings().worker_metrics_port)
    while True:
        try:
            if run_once():
                continue
        except Exception:
            logger.exception("Unable to service ingestion queue")
        time.sleep(get_settings().job_poll_seconds)


if __name__ == "__main__":
    main()
