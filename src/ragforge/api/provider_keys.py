"""Authenticated, write-only provider credentials for the current tenant."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, SecretStr, field_validator
from sqlalchemy.orm import Session

from ragforge.core.auth import current_tenant
from ragforge.core.provider_keys import ProviderName, delete_key, listed_providers, store_key
from ragforge.db.session import get_db

router = APIRouter(prefix="/v1/provider-keys", tags=["provider keys"])
Tenant = Annotated[UUID, Depends(current_tenant)]
DB = Annotated[Session, Depends(get_db)]


class ProviderKeyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: SecretStr

    @field_validator("api_key")
    @classmethod
    def valid_key(cls, value: SecretStr) -> SecretStr:
        token = value.get_secret_value()
        if not (
            1 <= len(token) <= 4096 and token.isascii() and token.isprintable() and " " not in token
        ):
            raise ValueError("Invalid API key")
        return value


class ProviderList(BaseModel):
    providers: list[str]


@router.get("")
def list_provider_keys(tenant: Tenant, db: DB, response: Response) -> ProviderList:
    response.headers["Cache-Control"] = "no-store"
    return ProviderList(providers=listed_providers(db, tenant))


@router.put("/{provider}", status_code=204)
def set_provider_key(
    provider: ProviderName, body: ProviderKeyInput, tenant: Tenant, db: DB
) -> Response:
    store_key(db, tenant, provider, body.api_key)
    db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.delete("/{provider}", status_code=204)
def remove_provider_key(provider: ProviderName, tenant: Tenant, db: DB) -> Response:
    delete_key(db, tenant, provider)
    db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
