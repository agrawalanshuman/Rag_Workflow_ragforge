from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config


@pytest.fixture(scope="session")
def migrated_db() -> None:
    project = Path(__file__).resolve().parents[1]
    command.upgrade(Config(str(project / "alembic.ini")), "head")


@pytest.fixture(autouse=True)
def prepare_database(request: pytest.FixtureRequest) -> None:
    if request.path.parent.name in {"integration", "e2e"}:
        request.getfixturevalue("migrated_db")
