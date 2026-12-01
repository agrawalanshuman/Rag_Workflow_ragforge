import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ragforge.core.config import get_settings
from ragforge.db.models import ProviderKey

type ProviderName = Literal["openai", "anthropic"]


class ProviderKeyError(RuntimeError):
    """Safe to report without exposing credentials or encrypted payloads."""


def _initialize(path: Path) -> bytes:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent) as staged:
        staged.write(Fernet.generate_key())
        staged.flush()
        os.fsync(staged.fileno())
        try:
            os.link(staged.name, path)
        except FileExistsError:
            pass  # A concurrent initializer published its complete key first.
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return path.read_bytes()


def _cipher(db: Session, *, initialize: bool = False) -> Fernet:
    settings = get_settings()
    try:
        if settings.provider_encryption_key is not None:
            return Fernet(settings.provider_encryption_key.get_secret_value())
        if settings.provider_key_file is not None:
            return Fernet(settings.provider_key_file.read_bytes().strip())
        path = settings.storage_dir / ".secrets" / "provider.key"
        try:
            key = path.read_bytes()
        except FileNotFoundError:
            if not initialize:
                raise
            # A missing key for an existing database must be restored from backup.
            if db.scalar(select(ProviderKey.tenant_id).limit(1)) is not None:
                key = path.read_bytes()
            else:
                key = _initialize(path)
        return Fernet(key.strip())
    except (OSError, ValueError) as exc:
        raise ProviderKeyError("Provider encryption key unavailable or invalid") from exc


def _binding(tenant_id: UUID, provider: str) -> bytes:
    return f"{tenant_id}:{provider}\0".encode("ascii")


def read_keys(db: Session, tenant_id: UUID) -> dict[str, SecretStr]:
    rows = db.execute(
        select(ProviderKey.provider, ProviderKey.ciphertext).where(
            ProviderKey.tenant_id == tenant_id
        )
    ).all()
    if not rows:
        return {}
    cipher = _cipher(db)
    keys = {}
    for provider, ciphertext in rows:
        try:
            payload = cipher.decrypt(ciphertext)
            prefix = _binding(tenant_id, provider)
            if not payload.startswith(prefix):
                raise InvalidToken
            keys[provider] = SecretStr(payload[len(prefix) :].decode("utf-8"))
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise ProviderKeyError("Stored provider credential could not be decrypted") from exc
    return keys


def listed_providers(db: Session, tenant_id: UUID) -> list[str]:
    return list(
        db.scalars(
            select(ProviderKey.provider)
            .where(ProviderKey.tenant_id == tenant_id)
            .order_by(ProviderKey.provider)
        )
    )


def store_key(db: Session, tenant_id: UUID, provider: ProviderName, key: SecretStr) -> None:
    cipher = _cipher(db, initialize=True)
    ciphertext = cipher.encrypt(_binding(tenant_id, provider) + key.get_secret_value().encode())
    statement = insert(ProviderKey).values(
        tenant_id=tenant_id, provider=provider, ciphertext=ciphertext
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[ProviderKey.tenant_id, ProviderKey.provider],
            set_={"ciphertext": statement.excluded.ciphertext},
        )
    )


def delete_key(db: Session, tenant_id: UUID, provider: ProviderName) -> None:
    db.execute(
        delete(ProviderKey).where(
            ProviderKey.tenant_id == tenant_id, ProviderKey.provider == provider
        )
    )
