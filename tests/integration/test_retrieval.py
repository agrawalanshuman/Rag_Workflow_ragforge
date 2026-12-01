from uuid import uuid4

from ragforge.db.models import Chunk, Document, Tenant
from ragforge.db.session import SessionLocal
from ragforge.retrieval.search import hybrid_search


def test_hybrid_fusion_scope_and_filters() -> None:
    with SessionLocal() as db:
        tenant, foreign = Tenant(), Tenant()
        db.add_all([tenant, foreign])
        db.flush()
        sources = [
            (tenant, "sunbeam schedule", [0.7, 0.7], "new", "ready"),
            (tenant, "maintenance notes", [1.0, 0.0], "new", "ready"),
            (tenant, "sunbeam", [1.0, 0.0], "new", "failed"),
            (tenant, "sunbeam", [1.0, 0.0, 0.0], "old", "ready"),
            (foreign, "sunbeam", [1.0, 0.0], "new", "ready"),
        ]
        documents = []
        for owner, content, vector, model, status in sources:
            doc = Document(
                tenant_id=owner.id,
                filename=f"{content}.txt",
                extension="txt",
                sha256=uuid4().hex,
                status=status,
            )
            db.add(doc)
            db.flush()
            db.add(
                Chunk(
                    document_id=doc.id,
                    tenant_id=owner.id,
                    text=content,
                    position=0,
                    embedding_model=model,
                    embedding=vector,
                )
            )
            documents.append(doc.id)
        db.flush()
        question = "What is the sunbeam?"
        hits = hybrid_search(db, tenant.id, question, [1.0, 0.0], "new", None, 5)
        assert [hit.document_id for hit in hits] == documents[:2]
        assert hybrid_search(db, tenant.id, question, [1.0, 0.0], "new", [], 5) == []
        filtered = hybrid_search(db, tenant.id, question, [1.0, 0.0], "new", documents[1:], 5)
        assert [hit.document_id for hit in filtered] == [documents[1]]
