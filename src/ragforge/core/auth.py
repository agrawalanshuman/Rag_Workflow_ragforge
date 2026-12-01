import hashlib
import secrets
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from ragforge.core.config import get_settings
from ragforge.core.limits import enforce_limit
from ragforge.db.models import ApiKey, Tenant
from ragforge.db.session import get_db

bearer = HTTPBearer(auto_error=False)


def hash_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_key(db: Session, tenant_id: UUID | None = None) -> tuple[UUID, str]:
    if tenant_id is None:
        tenant = Tenant()
        db.add(tenant)
        db.flush()
        tenant_id = tenant.id
    elif db.get(Tenant, tenant_id) is None:
        raise ValueError("unknown tenant")
    token = secrets.token_urlsafe(32)
    db.add(ApiKey(key_hash=hash_key(token), tenant_id=tenant_id))
    db.commit()
    return tenant_id, token


def current_tenant(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> UUID:
    key = db.get(ApiKey, hash_key(credentials.credentials)) if credentials else None
    if key is None:
        raise HTTPException(401, "Invalid API key", headers={"WWW-Authenticate": "Bearer"})
    tenant_id = key.tenant_id
    db.rollback()  # Release the connection before streaming a multipart upload.
    return tenant_id


def limit_upload(tenant: Annotated[UUID, Depends(current_tenant)]) -> UUID:
    enforce_limit(tenant, "uploads", get_settings().uploads_per_minute)
    return tenant


def limit_query(tenant: Annotated[UUID, Depends(current_tenant)]) -> UUID:
    enforce_limit(tenant, "queries", get_settings().queries_per_minute)
    return tenant
