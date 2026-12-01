"""Measure document recall@5 and mean reciprocal rank on the bundled original corpus."""

import json
import os
import tempfile
from pathlib import Path
from statistics import mean

from pydantic import BaseModel, Field, TypeAdapter

from ragforge.core.config import get_settings
from ragforge.core.storage import get_storage
from ragforge.db.models import Document, Tenant
from ragforge.db.session import SessionLocal
from ragforge.ingestion.pipeline import ingest
from ragforge.providers.embeddings import embed_batch, get_embedder
from ragforge.retrieval.rerank import rerank
from ragforge.retrieval.search import hybrid_search


class Example(BaseModel):
    question: str = Field(min_length=1)
    relevant: set[str] = Field(min_length=1)


def scores(filenames: list[str], relevant: set[str]) -> tuple[float, float]:
    ranked = list(dict.fromkeys(filenames))
    recall = len(relevant.intersection(ranked[:5])) / len(relevant)
    reciprocal = next((1 / rank for rank, name in enumerate(ranked, 1) if name in relevant), 0.0)
    return recall, reciprocal


def evaluate() -> dict[str, float | str]:
    directory = Path(__file__).resolve().parent
    examples = TypeAdapter(list[Example]).validate_json((directory / "golden.json").read_bytes())
    corpus = sorted((directory / "corpus").glob("*.md"))
    names = {file.name for file in corpus}
    if not examples or any(not item.relevant <= names for item in examples):
        raise ValueError("golden set is empty or references a missing corpus document")
    storage = get_storage()
    provider = get_embedder()
    recalls, reciprocals = [], []
    # All rows live in one uncommitted transaction and roll back on close.
    with SessionLocal() as db:
        tenant = Tenant()
        db.add(tenant)
        db.flush()
        chunk_count = 0
        for file in corpus:
            with file.open("rb") as source, storage.stage(source) as staged:
                document = Document(
                    tenant_id=tenant.id, sha256=staged.digest, filename=file.name, extension="md"
                )
                db.add(document)
                db.flush()
                storage.publish(staged, tenant.id, document.id)
            ingest(db, document)
            chunk_count += document.chunk_count
        db.flush()
        settings = get_settings()
        for item in examples:
            vector = embed_batch(provider, [item.question])[0]
            hits = hybrid_search(
                db, tenant.id, item.question, vector, provider.model_id, None, chunk_count
            )
            if settings.rerank_enabled:
                hits = rerank(item.question, hits, settings.rerank_model)
            recall, reciprocal = scores([hit.filename for hit in hits], item.relevant)
            recalls.append(recall)
            reciprocals.append(reciprocal)
    return {
        "documents": len(corpus),
        "questions": len(examples),
        "embedding_model": provider.model_id,
        "recall@5": mean(recalls),
        "mrr": mean(reciprocals),
    }


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="ragforge-eval-") as temporary:
        os.environ["STORAGE_DIR"] = temporary
        os.environ.setdefault("EMBEDDING_PROVIDER", "fake")
        get_settings.cache_clear()
        print(json.dumps(evaluate(), indent=2))


if __name__ == "__main__":
    main()
