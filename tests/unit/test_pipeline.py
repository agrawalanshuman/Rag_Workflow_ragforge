from pathlib import Path

import pytest

from ragforge.ingestion.pipeline import InvalidDocument, parse_document
from ragforge.providers.embeddings import FakeEmbedder, embed_batch
from tests.helpers import make_pdf


def test_native_subprocess_preserves_page_and_reports_scanned_pdf(tmp_path: Path) -> None:
    path = tmp_path / "input.pdf"
    path.write_bytes(make_pdf("Fine ember"))
    with parse_document(path, "pdf") as (pages, chunks):
        assert pages == 1
        assert list(chunks) == [("Fine ember", 1, None)]
    path.write_bytes(make_pdf(""))
    with pytest.raises(InvalidDocument, match="no extractable text; OCR not supported"):
        with parse_document(path, "pdf"):
            pytest.fail("empty PDF was accepted")


def test_embed_batch_retries_and_validates_cardinality(monkeypatch: pytest.MonkeyPatch) -> None:
    class Flaky:
        model_id = "test"

        def __init__(self) -> None:
            self.attempts = 0

        def embed(self, texts: list[str]) -> list[list[float]]:
            self.attempts += 1
            if self.attempts == 1:
                raise TimeoutError()
            if self.attempts == 2:
                return []
            return FakeEmbedder().embed(texts)

    sleeps: list[float] = []
    monkeypatch.setattr("ragforge.providers.embeddings.time.sleep", sleeps.append)
    assert embed_batch(Flaky(), ["Ember"]) == FakeEmbedder().embed(["ember"])
    assert sleeps == [0.25, 0.5]
