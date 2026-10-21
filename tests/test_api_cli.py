import pytest
from fastapi.testclient import TestClient

from healthcheck.api import app
from healthcheck.evals import serve
from main import main


@pytest.fixture
def broken_site(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # reports and state go to a temp folder
    monkeypatch.delenv("CLAUDE_KEY", raising=False)
    server, base = serve(broken=True)
    yield base + "/"
    server.shutdown()


def test_api_needs_token_and_allowlist(broken_site, monkeypatch):
    client = TestClient(app)
    assert client.get("/health").json() == {"status": "ok"}
    body = {"url": broken_site, "max_pages": 10}
    assert client.post("/check", json=body).status_code == 401  # no token configured at all

    monkeypatch.setenv("HEALTHCHECK_API_TOKEN", "t0ken")
    auth = {"Authorization": "Bearer t0ken"}
    assert client.post("/check", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 401
    monkeypatch.setenv("ALLOWED_TARGETS", "aintropy.ai")
    assert client.post("/check", json=body, headers=auth).status_code == 403  # not on the allowlist
    assert client.post("/check", json={"url": "file:///etc/passwd"}, headers=auth).status_code == 422

    monkeypatch.setenv("ALLOWED_TARGETS", "aintropy.ai,127.0.0.1")
    r = client.post("/check", json=body, headers=auth)
    assert r.status_code == 200 and r.json()["status"] == "degraded"  # homepage up, /about returns 500


def test_cli_exit_code_for_ci(broken_site, tmp_path):
    assert main(["check", broken_site, "--no-llm", "--out", str(tmp_path / "r")]) == 0  # default: never fail
    assert main(["check", broken_site, "--no-llm", "--out", str(tmp_path / "r"), "--fail-on", "high"]) == 1
    assert (tmp_path / "r" / "127.0.0.1.md").exists()
