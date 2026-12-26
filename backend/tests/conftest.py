import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

TEST_BOOTSTRAP_TOKEN = "test-bootstrap-token-secret-at-least-32-chars"

_external_db_url = os.environ.get("QA_TEST_DATABASE_URL", "").strip()
if _external_db_url:
    os.environ["DATABASE_URL"] = _external_db_url
    _USING_EXTERNAL_POSTGRES = _external_db_url.startswith("postgresql")
else:
    _tmpdir = tempfile.mkdtemp(prefix="qa_studio_test_")
    _test_db_path = Path(_tmpdir) / "test.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{_test_db_path.as_posix()}"
    _USING_EXTERNAL_POSTGRES = False

os.environ["ENVIRONMENT"] = "test"
os.environ["QA_RUNNER_ENV"] = "test"
os.environ["ALLOW_UNSANDBOXED_DEV_RUNNER"] = "false"
os.environ["SECRET_KEY"] = "test-secret-key-at-least-32-chars-long"
os.environ["BOOTSTRAP_TOKEN"] = TEST_BOOTSTRAP_TOKEN

from app.core.config import get_settings

get_settings.cache_clear()

from app.db.base import Base
from app.db.session import engine
from app.main import app


@pytest.fixture(autouse=True)
def reset_database():
    if _USING_EXTERNAL_POSTGRES:
        # Preserva el esquema creado por `alembic upgrade head` y limpia datos sin depender del orden.
        table_names = [f'"{tbl.name}"' for tbl in Base.metadata.sorted_tables]
        if table_names:
            with engine.begin() as conn:
                conn.execute(text(f"TRUNCATE TABLE {', '.join(table_names)} RESTART IDENTITY CASCADE"))
        yield
    else:
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)
