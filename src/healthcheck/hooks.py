"""Action layer: tell other systems about new and resolved incidents.

Every connector is switched on by an environment variable, and nothing is sent without --notify.
An incident alerts once when it appears and once when it is resolved, not on every run.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path

import httpx


def fingerprint(incident: dict, findings_by_id: dict) -> str:
    keys = sorted(findings_by_id[i]["key"] for i in incident["finding_ids"])
    return hashlib.sha1("\n".join(keys).encode()).hexdigest()[:12]


def send(connector: str, url: str, payload: dict, secret: str | None = None) -> dict:
    """POST JSON. HTTPS only (localhost allowed for testing). Signed with HMAC-SHA256 when a secret is set.
    The URL is never logged: Slack and webhook URLs are secrets themselves."""
    if not url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        return {"connector": connector, "ok": False, "error": "refused: URL must use https"}
    body = json.dumps(payload).encode()
    headers = {"content-type": "application/json"}
    if secret:
        headers["X-Signature-256"] = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    error = ""
    for _ in range(2):  # one retry
        try:
            r = httpx.post(url, content=body, headers=headers, timeout=10)
            if r.status_code < 300:
                return {"connector": connector, "ok": True}
            error = f"HTTP {r.status_code}"
        except httpx.HTTPError as e:
            error = type(e).__name__
    return {"connector": connector, "ok": False, "error": error}


def slack_text(report: dict, new: list[dict], resolved: list[str]) -> str:
    lines = [f"*Website health: {report['status'].upper()}* for {report['target']}", report["summary"]]
    lines += [f"• [{i['severity']}] {i['title']}: {i['fix']}" for i in new]
    if resolved:
        lines.append(f"Resolved since last run: {len(resolved)} incident(s)")
    return "\n".join(lines)


def github_issues(new: list[dict], report: dict) -> list[dict]:
    """One issue per new incident, skipped if an open issue with the same title exists."""
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com") + f"/repos/{os.environ['GITHUB_REPO']}/issues"
    headers = {"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"}
    try:
        r = httpx.get(api, params={"labels": "website-health", "state": "open", "per_page": 100},
                      headers=headers, timeout=10)
        r.raise_for_status()
        existing = {i["title"] for i in r.json()}
        results = []
        for inc in new:
            title = f"[{inc['severity']}] {inc['title']}"
            if title in existing:
                continue
            urls = "\n".join(f"- {f['url']} ({f['evidence']})" for f in report["findings"]
                             if f["id"] in inc["finding_ids"])
            body = f"**Likely cause:** {inc['likely_cause']}\n\n**Fix:** {inc['fix']}\n\n**Where:**\n{urls}"
            r = httpx.post(api, json={"title": title, "body": body, "labels": ["website-health"]},
                           headers=headers, timeout=10)
            results.append({"connector": "github", "ok": r.status_code < 300, "issue": title})
        return results
    except httpx.HTTPError as e:
        return [{"connector": "github", "ok": False, "error": type(e).__name__}]


def act(report: dict, notify: bool, state_path: str | Path) -> list[dict]:
    by_id = {f["id"]: f for f in report["findings"]}
    current = {fingerprint(i, by_id): i for i in report["incidents"] if i["action"] != "ignore"}
    state_path = Path(state_path)
    previous = set(json.loads(state_path.read_text())) if state_path.exists() else set()
    new = [i for fp, i in current.items() if fp not in previous]
    resolved = sorted(previous - current.keys())
    if not notify:
        return [{"connector": "dry-run", "would_alert_new": len(new), "would_report_resolved": len(resolved)}]

    results = []
    if new or resolved:
        payload = {"target": report["target"], "status": report["status"], "summary": report["summary"],
                   "new_incidents": new, "resolved_fingerprints": resolved, "checked_at": report["checked_at"]}
        if os.environ.get("WEBHOOK_URL"):
            results.append(send("webhook", os.environ["WEBHOOK_URL"], payload, os.environ.get("WEBHOOK_SECRET")))
        if os.environ.get("SLACK_WEBHOOK_URL"):
            results.append(send("slack", os.environ["SLACK_WEBHOOK_URL"], {"text": slack_text(report, new, resolved)}))
        if new and os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPO"):
            results += github_issues(new, report)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(sorted(current)))
    return results or [{"connector": "none", "note": "nothing new to send, or no connector configured"}]
