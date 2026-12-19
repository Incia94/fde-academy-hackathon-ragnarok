import os
import sys

os.environ.setdefault("DENSE_ENABLED", "false")
os.environ.setdefault("LLM_ENABLED", "false")
os.environ["GUARDIAN_DB"] = "/tmp/lanesure_guardian_test.db"  # tests never touch the app's own Guardian store
if os.path.exists(os.environ["GUARDIAN_DB"]):
    os.remove(os.environ["GUARDIAN_DB"])
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def kb():
    from ingestion import kb as kb_mod
    return kb_mod.build()


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app)


@pytest.fixture
def ask(client):
    def _ask(q, uid="ST-003", role="claims_executive", conv=None, headers=None):
        r = client.post("/ask", json={"question": q, "user": {"id": uid, "role": role}, "conversation_id": conv}, headers=headers or {})
        assert r.status_code == 200, r.text
        return r.json()
    return _ask
