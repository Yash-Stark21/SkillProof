"""Run the local API against the configured isolated acceptance database."""

from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from app.core.config import Settings

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    settings = Settings()
    if not settings.test_database_url:
        raise RuntimeError("TEST_DATABASE_URL is required for live acceptance.")
    test_url = make_url(settings.test_database_url)
    if (
        test_url.get_backend_name() != "postgresql"
        or not test_url.database
        or not test_url.database.endswith("_test")
    ):
        raise RuntimeError(
            "Live acceptance requires an isolated PostgreSQL database ending in '_test'."
        )
    os.environ["DATABASE_URL"] = settings.test_database_url
    alembic = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic.set_main_option(
        "sqlalchemy.url",
        settings.test_database_url.replace("%", "%%"),
    )
    command.upgrade(alembic, "head")

    import uvicorn

    from app.main import app

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8000,
        loop="app.core.event_loop:selector_event_loop",
    )


if __name__ == "__main__":
    main()
