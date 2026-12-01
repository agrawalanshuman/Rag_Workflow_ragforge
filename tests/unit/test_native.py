from pathlib import Path
from zipfile import ZipFile

import pytest
import ragcore

from tests.helpers import make_pdf


@pytest.mark.parametrize("extension", ["pdf", "docx", "md", "html", "csv", "txt"])
def test_native_formats(tmp_path: Path, extension: str) -> None:
    path = tmp_path / f"source.{extension}"
    if extension == "pdf":
        path.write_bytes(make_pdf("Zephyr"))
    elif extension == "docx":
        with ZipFile(path, "w") as archive:
            archive.writestr(
                "word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>Zephyr</w:t></w:r></w:p></w:body></w:document>",
            )
    else:
        path.write_text(
            {
                "md": "# Guide\n\nZephyr",
                "html": "<h1>Guide</h1><p>Zephyr</p>",
                "csv": "name,color\nZephyr,green",
                "txt": "Zephyr",
            }[extension]
        )
    pages, chunks = ragcore.process_file(str(path), extension, 512, 64)
    assert pages == 1
    assert "Zephyr" in " ".join(text for text, _, _ in chunks)
    if extension == "pdf":
        assert chunks[0][1] == 1


def test_blank_pdf(tmp_path: Path) -> None:
    path = tmp_path / "blank.pdf"
    path.write_bytes(make_pdf(""))
    with pytest.raises(Exception, match="no extractable text; OCR not supported"):
        ragcore.process_file(str(path), "pdf", 512, 64)


def test_chunk_metadata_and_normalization(tmp_path: Path) -> None:
    path = tmp_path / "notes.md"
    path.write_text(
        "# Field guide\n\nCafe\u0301\t  samples arrive Monday.\n\n# Schedule\n\nTeams return Friday."
    )
    _, chunks = ragcore.process_file(str(path), "md", 3, 1)
    texts = " ".join(chunk[0] for chunk in chunks)
    assert "Café" in texts
    assert all("\t" not in text for text, _, _ in chunks)
    assert any(heading == "Field guide" and "Café" in text for text, _, heading in chunks)
    assert any(heading == "Schedule" and "Friday" in text for text, _, heading in chunks)
