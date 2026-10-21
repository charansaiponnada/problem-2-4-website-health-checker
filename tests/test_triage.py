import json
import sys

import pytest

from healthcheck import triage
from healthcheck.checks import Finding

FINDINGS = [
    Finding("availability", "critical", "https://x.com/", "homepage returns HTTP 500", id="F1"),
    Finding("seo", "medium", "https://x.com/a", "missing <title>", id="F2"),
    Finding("seo", "low", "https://x.com/b", "missing meta description", id="F3"),
]

# A fake `claude -p` that gives an unsafe answer: it ignores the outage, invents F99 and leaves out F2 and F3.
FAKE_CLAUDE = """
import json, os, sys
sys.stdin.read()
print(json.dumps({"is_error": False, "total_cost_usd": 0.0012, "structured_output": {
    "summary": "token=" + os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", ""),
    "incidents": [{"title": "Homepage error", "severity": "low", "finding_ids": ["F1", "F99"],
                   "likely_cause": "bad deploy", "fix": "roll back", "owner": "devops", "action": "ignore"}]}}))
"""


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE)
    monkeypatch.setattr(triage, "claude_command", lambda: [sys.executable, str(script)])
    monkeypatch.setenv("CLAUDE_KEY", "fake-test-key")
    return script


def test_guardrails_fix_unsafe_answer(fake_claude):
    r = triage.triage("https://x.com", FINDINGS)
    assert r["engine"] == "claude" and r["cost_usd"] == 0.0012
    assert r["summary"] == "token=fake-test-key"  # CLAUDE_KEY reaches the CLI as its token
    top = r["incidents"][0]
    assert top["severity"] == "critical" and top["action"] == "page_oncall"  # never downgrade an outage
    assert top["finding_ids"] == ["F1"]  # made-up id removed
    covered = {i for inc in r["incidents"] for i in inc["finding_ids"]}
    assert covered == {"F1", "F2", "F3"}  # left-out findings added back
    assert len(r["guardrail_notes"]) == 4
    assert r["status"] == "critical"  # status comes from the facts, not from Claude


def test_broken_claude_falls_back_to_rules(fake_claude):
    fake_claude.write_text("print('not json')")
    r = triage.triage("https://x.com", FINDINGS)
    assert r["engine"] == "rules" and "Claude unavailable" in r["guardrail_notes"][0]
    assert r["incidents"][0]["action"] == "page_oncall"


def test_no_claude_call_without_key_or_when_healthy(monkeypatch):
    monkeypatch.delenv("CLAUDE_KEY", raising=False)
    monkeypatch.setattr(triage, "ask_claude", lambda *a: pytest.fail("Claude must not be called"))
    assert triage.triage("https://x.com", FINDINGS)["engine"] == "rules"
    monkeypatch.setenv("CLAUDE_KEY", "fake-test-key")
    healthy = triage.triage("https://x.com", [FINDINGS[2]])  # only a low finding
    assert healthy["engine"] == "none" and healthy["status"] == "healthy" and healthy["cost_usd"] == 0


def test_schema_only_allows_known_actions():
    props = triage.SCHEMA["properties"]["incidents"]["items"]["properties"]
    assert props["action"]["enum"] == ["page_oncall", "open_ticket", "ignore"]
    json.dumps(triage.SCHEMA)  # must be valid JSON for --json-schema
