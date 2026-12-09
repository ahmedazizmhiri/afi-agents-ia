"""Harnais de test : base SQLite isolée, LLM désactivé, données de démonstration chargées."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# L'environnement doit être fixé AVANT l'import de l'application.
_TMP = Path(tempfile.mkdtemp(prefix="afi-tests-"))
os.environ["AFI_VAR_DIR"] = str(_TMP)
os.environ["AFI_DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["AFI_LLM_PROVIDER"] = "none"
os.environ["AFI_DEMO_MODE"] = "true"
os.environ["AFI_AUTH_MODE"] = "demo"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import db as core_db  # noqa: E402


@pytest.fixture(scope="session")
def client() -> TestClient:
    from app.main import app

    with TestClient(app) as c:  # déclenche le lifespan : schéma + données de démo
        yield c


@pytest.fixture()
def db(client):  # noqa: ARG001 - garantit que le schéma existe
    s = core_db.session()
    try:
        yield s
    finally:
        s.close()


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
