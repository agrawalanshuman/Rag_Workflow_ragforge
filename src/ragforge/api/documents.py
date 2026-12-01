"""Tenant-scoped upload, status, list, and deletion routes."""

import logging
from collections.abc import AsyncGenerator, AsyncIterator
from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from ragforge.core.auth import current_tenant, limit_upload
from ragforge.core.config import get_settings
from ragforge.core.provider_keys import read_keys
from ragforge.core.storage import get_storage
from ragforge.db.models import Document, Job
from ragforge.db.session import get_db
from ragforge.providers import MissingProviderKey
from ragforge.providers.embeddings import get_embedder

router = APIRouter(prefix="/v1/documents", tags=["documents"])
logger = logging.getLogger(__name__)
DB = Annotated[Session, Depends(get_db)]
TenantID = Annotated[UUID, Depends(current_tenant)]
SUPPORTED = {"pdf", "docx", "txt", "md", "html", "csv"}


class DocumentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    filename: str
    status: str
    error: str | None
    page_count: int
    chunk_count: int
    created_at: datetime


class DocumentPage(BaseModel):
    items: list[DocumentView]
    limit: int
    offset: int


class UploadTooLarge(MultiPartException):
    pass


async def uploaded_file(request: Request) -> AsyncIterator[UploadFile]:
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "multipart/form-data"
    ):
        raise HTTPException(415, "Expected multipart/form-data")
    limit = get_settings().max_upload_bytes

    async def bounded_body() -> AsyncGenerator[bytes, None]:
        received = 0
        async for block in request.stream():
            received += len(block)
            # Allow framing and headers while bounding the spool for chunked requests.
            if received > limit + 65536:
                raise UploadTooLarge("Upload exceeds the configured limit")
            yield block

    try:
        form = await MultiPartParser(
            request.headers, bounded_body(), max_files=1, max_fields=0
        ).parse()
    except UploadTooLarge as exc:
        raise HTTPException(413, exc.message) from exc
    except MultiPartException as exc:
        raise HTTPException(400, exc.message) from exc
    try:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise HTTPException(422, "Expected one file in multipart field 'file'")
        if file.size is None or file.size > limit:
            raise HTTPException(413, "Upload exceeds the configured limit")
        yield file
    finally:
        await form.close()


_file_schema = {
    "type": "object",
    "required": ["file"],
    "properties": {"file": {"type": "string", "format": "binary"}},
}


@router.post(
    "",
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"multipart/form-data": {"schema": _file_schema}},
        }
    },
)
def upload_document(
    tenant_id: Annotated[UUID, Depends(limit_upload)],
    file: Annotated[UploadFile, Depends(uploaded_file)],
    db: DB,
) -> DocumentView:
    filename = PurePosixPath((file.filename or "").replace("\\", "/")).name
    if not filename or len(filename) > 255 or not filename.isprintable():
        raise HTTPException(422, "Invalid filename")
    extension = PurePosixPath(filename).suffix.lower().lstrip(".")
    if extension not in SUPPORTED:
        raise HTTPException(415, "Unsupported document type")
    try:
        get_embedder(read_keys(db, tenant_id))
    except MissingProviderKey as exc:
        raise HTTPException(409, str(exc)) from exc
    storage = get_storage()
    document_id = uuid4()
    with storage.stage(file.file) as staged:
        statement = (
            insert(Document)
            .values(
                id=document_id,
                tenant_id=tenant_id,
                sha256=staged.digest,
                filename=filename,
                extension=extension,
            )
            .on_conflict_do_nothing(constraint="uq_documents_digest")
            .returning(Document)
        )
        while (document := db.scalars(statement).one_or_none()) is None:
            existing = db.scalar(
                select(Document).where(
                    Document.tenant_id == tenant_id, Document.sha256 == staged.digest
                )
            )
            if existing is not None:
                return DocumentView.model_validate(existing)
            # A concurrent delete removed the conflicting row. Try inserting again.
        db.add(Job(tenant_id=tenant_id, document_id=document_id))
        db.flush()
        storage.publish(staged, tenant_id, document_id)
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            # A lost commit reply can mean that PostgreSQL already committed.
            if (
                db.scalar(
                    select(Document.id).where(
                        Document.tenant_id == tenant_id, Document.id == document_id
                    )
                )
                is None
            ):
                storage.remove(tenant_id, document_id)
            raise
    logger.info("document queued", extra={"document_id": str(document_id)})
    return DocumentView.model_validate(document)


@router.get("")
def list_documents(
    tenant_id: TenantID,
    db: DB,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentPage:
    rows = db.scalars(
        select(Document)
        .where(Document.tenant_id == tenant_id)
        .order_by(Document.created_at.desc(), Document.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return DocumentPage(
        items=[DocumentView.model_validate(row) for row in rows], limit=limit, offset=offset
    )


@router.get("/{document_id}")
def get_document(document_id: UUID, tenant_id: TenantID, db: DB) -> DocumentView:
    row = db.scalar(
        select(Document).where(Document.id == document_id, Document.tenant_id == tenant_id)
    )
    if row is None:
        raise HTTPException(404, "Document not found")
    return DocumentView.model_validate(row)


@router.delete("/{document_id}", status_code=204)
def delete_document(document_id: UUID, tenant_id: TenantID, db: DB) -> Response:
    document = db.scalar(
        select(Document)
        .where(Document.tenant_id == tenant_id, Document.id == document_id)
        .with_for_update()
    )
    if document is None:
        # A retry can finish raw-file cleanup after an interrupted deletion.
        get_storage().remove(tenant_id, document_id)
        raise HTTPException(404, "Document not found")
    db.delete(document)
    db.commit()
    get_storage().remove(tenant_id, document_id)
    logger.info("document deleted", extra={"document_id": str(document_id)})
    return Response(status_code=204)
