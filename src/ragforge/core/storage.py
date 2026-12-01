"""Raw document storage. Tenant and document UUIDs are the only path components."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO, Protocol
from uuid import UUID

from ragforge.core.config import get_settings


@dataclass(frozen=True)
class StagedFile:
    path: Path
    digest: str


class Storage(Protocol):
    def stage(self, source: BinaryIO) -> AbstractContextManager[StagedFile]: ...
    def publish(self, staged: StagedFile, tenant_id: UUID, document_id: UUID) -> None: ...
    def path(self, tenant_id: UUID, document_id: UUID) -> Path: ...
    def remove(self, tenant_id: UUID, document_id: UUID) -> None: ...


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root

    @contextmanager
    def stage(self, source: BinaryIO) -> Iterator[StagedFile]:
        self.root.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.root, delete_on_close=False) as target:
            digest = sha256()
            while block := source.read(1024 * 1024):
                target.write(block)
                digest.update(block)
            target.close()
            yield StagedFile(Path(target.name), digest.hexdigest())

    def path(self, tenant_id: UUID, document_id: UUID) -> Path:
        return self.root / str(tenant_id) / str(document_id)

    def publish(self, staged: StagedFile, tenant_id: UUID, document_id: UUID) -> None:
        target = self.path(tenant_id, document_id)
        target.parent.mkdir(exist_ok=True)
        # Keep the staging name until its context manager unlinks it.
        target.hardlink_to(staged.path)

    def remove(self, tenant_id: UUID, document_id: UUID) -> None:
        self.path(tenant_id, document_id).unlink(missing_ok=True)


def get_storage() -> Storage:
    return LocalStorage(get_settings().storage_dir)
