import json
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import batched
from pathlib import Path

from pydantic import TypeAdapter
from sqlalchemy.orm import Session

from ragforge.core.config import get_settings
from ragforge.core.provider_keys import read_keys
from ragforge.core.storage import get_storage
from ragforge.db.models import Chunk, Document
from ragforge.providers.embeddings import embed_batch, get_embedder

type ParsedChunk = tuple[str, int | None, str | None]
_chunk = TypeAdapter(tuple[str, int | None, str | None])


class InvalidDocument(ValueError):
    pass


@contextmanager
def parse_document(path: Path, extension: str) -> Iterator[tuple[int, Iterator[ParsedChunk]]]:
    settings = get_settings()
    args = [
        sys.executable,
        "-m",
        "ragforge.ingestion.parse",
        str(path),
        extension,
        str(settings.chunk_tokens),
        str(settings.chunk_overlap),
    ]
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        try:
            result = subprocess.run(args, stdout=output, stderr=errors, timeout=90, check=False)
        except subprocess.TimeoutExpired as exc:
            raise InvalidDocument("document parsing exceeded the time limit") from exc
        if result.returncode == 2:
            errors.seek(0)
            raise InvalidDocument(errors.read(500).decode(errors="replace").strip())
        if result.returncode:
            raise RuntimeError("document parser failed or exceeded its resource limit")
        output.seek(0)
        pages = int(output.readline())
        yield pages, (_chunk.validate_python(json.loads(line)) for line in output)


def ingest(session: Session, document: Document) -> None:
    path = get_storage().path(document.tenant_id, document.id)
    provider = get_embedder(read_keys(session, document.tenant_id))
    count = 0
    with parse_document(path, document.extension) as (pages, chunks):
        for batch in batched(chunks, get_settings().embedding_batch_size):
            vectors = embed_batch(provider, [chunk[0] for chunk in batch])
            for (content, page, heading), vector in zip(batch, vectors, strict=True):
                session.add(
                    Chunk(
                        tenant_id=document.tenant_id,
                        document_id=document.id,
                        position=count,
                        text=content,
                        page=page,
                        heading=heading,
                        embedding=vector,
                        embedding_model=provider.model_id,
                    )
                )
                count += 1
            session.flush()
    if not count:
        raise InvalidDocument("no extractable text")
    document.page_count = pages
    document.chunk_count = count
    document.error = None
    document.status = "ready"
