import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TEST_BOOTSTRAP_TOKEN = "test-bootstrap-token-secret-at-least-32-chars"

_tmpdir = tempfile.mkdtemp(prefix="qa_studio_test_")
_test_db_path = Path(_tmpdir) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_test_db_path.as_posix()}"
os.environ["ENVIRONMENT"] = "test"
os.environ["SECRET_KEY"] = "test-secret-key-at-least-32-chars-long"
os.environ["BOOTSTRAP_TOKEN"] = TEST_BOOTSTRAP_TOKEN

from app.core.config import get_settings

get_settings.cache_clear()

from app.db.base import Base
from app.db.session import engine
from app.main import app


@pytest.fixture(autouse=True)
def reset_database():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)
