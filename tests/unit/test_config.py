import pytest
from pydantic import ValidationError

from ragforge.core.config import Settings


def test_overlap_must_leave_room_for_new_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHUNK_TOKENS", "64")
    monkeypatch.setenv("CHUNK_OVERLAP", "64")
    with pytest.raises(ValidationError, match="CHUNK_OVERLAP"):
        Settings()
