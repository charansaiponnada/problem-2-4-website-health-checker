import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from healthcheck import hooks

REPORT = {
    "target": "https://x.com", "status": "critical", "summary": "Homepage down.", "checked_at": "2026-10-21T00:00:00",
    "incidents": [
        {"title": "Homepage down", "severity": "critical", "finding_ids": ["F1"], "likely_cause": "deploy",
         "fix": "roll back", "owner": "devops", "action": "page_oncall"},
        {"title": "Missing description", "severity": "low", "finding_ids": ["F2"], "likely_cause": "",
         "fix": "add it", "owner": "content", "action": "ignore"},
    ],
    "findings": [{"id": "F1", "key": "availability|https://x.com/|down", "url": "https://x.com/", "evidence": "500"},
                 {"id": "F2", "key": "seo|https://x.com/|desc", "url": "https://x.com/", "evidence": ""}],
}


@pytest.fixture
def receiver():
    """A local server that records every request, like Slack / a webhook / the GitHub API would."""
    got = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _reply(self, status, body=b"{}"):
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            got.append(("GET", self.path, dict(self.headers), b""))
            self._reply(200, b"[]")

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append(("POST", self.path, dict(self.headers), body))
            self._reply(201)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", got
    server.shutdown()


def test_dry_run_sends_nothing(receiver, tmp_path, monkeypatch):
    url, got = receiver
    monkeypatch.setenv("WEBHOOK_URL", url + "/hook")
    actions = hooks.act(REPORT, notify=False, state_path=tmp_path / "s.json")
    assert actions[0]["would_alert_new"] == 1 and got == [] and not (tmp_path / "s.json").exists()


def test_signed_webhook_alerts_once_then_resolves(receiver, tmp_path, monkeypatch):
    url, got = receiver
    monkeypatch.setenv("WEBHOOK_URL", url + "/hook")
    monkeypatch.setenv("WEBHOOK_SECRET", "s3cret")
    state = tmp_path / "s.json"

    assert hooks.act(REPORT, True, state) == [{"connector": "webhook", "ok": True}]
    _, path, headers, body = got[0]
    expected = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert path == "/hook" and headers["X-Signature-256"] == expected
    payload = json.loads(body)
    assert [i["title"] for i in payload["new_incidents"]] == ["Homepage down"]  # "ignore" incidents never alert

    hooks.act(REPORT, True, state)
    assert len(got) == 1  # same incident again: no second alert

    hooks.act({**REPORT, "status": "healthy", "incidents": []}, True, state)
    assert len(got) == 2 and len(json.loads(got[1][3])["resolved_fingerprints"]) == 1


def test_refuses_plain_http_webhook():
    assert hooks.send("webhook", "http://example.com/hook", {})["error"] == "refused: URL must use https"


def test_github_issue_connector(receiver, tmp_path, monkeypatch):
    url, got = receiver
    monkeypatch.setenv("GITHUB_API_URL", url)
    monkeypatch.setenv("GITHUB_REPO", "acme/site")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    results = hooks.act(REPORT, True, tmp_path / "s.json")
    assert results == [{"connector": "github", "ok": True, "issue": "[critical] Homepage down"}]
    method, path, headers, body = got[-1]
    assert method == "POST" and path == "/repos/acme/site/issues" and headers["Authorization"] == "Bearer test-token"
    assert json.loads(body)["labels"] == ["website-health"]
