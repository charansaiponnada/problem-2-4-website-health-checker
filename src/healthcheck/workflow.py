"""The workflow: plan -> check (in parallel) -> reason -> act -> report."""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

from . import checks, hooks, triage
from .checks import HEADERS, Finding


async def run_checks(url: str, max_pages: int = 30, max_links: int = 300) -> tuple[list[Finding], dict]:
    start = time.perf_counter()
    limits = httpx.Limits(max_connections=10)
    async with httpx.AsyncClient(follow_redirects=True, timeout=10, limits=limits,
                                 headers=HEADERS) as client:
        findings, home_page, home_r = await checks.check_page(client, url, is_home=True)
        (sitemap_pages, disallow, found), tls, redirect, email = await asyncio.gather(
            checks.discover(client, url), checks.check_tls(url),
            checks.check_https_redirect(client, url), checks.check_email_dns(client, url))
        findings += found + tls + redirect + email
        if home_r is not None and home_r.status_code < 400:
            findings += checks.check_headers(home_r)

        pages = checks.pick_pages(url, home_page, sitemap_pages, disallow, max_pages)
        parsed = {home_page.url: home_page} if home_page else {}
        results = await asyncio.gather(*(checks.check_page(client, p, found_on=src) for p, src in pages.items()))
        for page_findings, page, _ in results:
            findings += page_findings
            if page:
                parsed[page.url] = page

        already = {u.rstrip("/") for u in [url, *pages, *parsed]}
        link_findings, n_links = await checks.check_links(client, parsed, already, max_links)
        findings += link_findings

    findings.sort(key=lambda f: (-triage.rank(f.severity), f.check, f.url))
    for i, f in enumerate(findings, 1):
        f.id = f"F{i}"
    return findings, {"pages_checked": 1 + len(pages), "links_checked": n_links,
                      "check_seconds": round(time.perf_counter() - start, 2)}


def run(url: str, max_pages: int = 30, notify: bool = False, out_dir: str | Path = "reports",
        state_path: str | Path = ".state/incidents.json", use_llm: bool | None = None) -> dict:
    start = time.perf_counter()
    findings, stats = asyncio.run(run_checks(url, max_pages))
    result = triage.triage(url, findings, use_llm)
    stats["total_seconds"] = round(time.perf_counter() - start, 2)
    report = {
        "target": url, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": result["status"], "summary": result["summary"], "engine": result["engine"],
        "cost_usd": result["cost_usd"], "stats": stats, "guardrail_notes": result["guardrail_notes"],
        "incidents": result["incidents"], "findings": [{**asdict(f), "key": f.key} for f in findings],
    }
    report["actions"] = hooks.act(report, notify, state_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    name = checks.site(url) or "report"
    (out / f"{name}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / f"{name}.md").write_text(to_markdown(report), encoding="utf-8")
    return report


def to_markdown(r: dict) -> str:
    s = r["stats"]
    lines = [f"# Website health: {r['target']}", "",
             f"**Status: {r['status'].upper()}** | checked {r['checked_at']} | {s['pages_checked']} pages, "
             f"{s['links_checked']} links | {s['total_seconds']}s | reasoning: {r['engine']} (${r['cost_usd']:.4f})",
             "", r["summary"], ""]
    if r["incidents"]:
        lines += ["## Incidents", "", "| severity | incident | action | owner | fix |", "|---|---|---|---|---|"]
        lines += [f"| {i['severity']} | {i['title']} | {i['action']} | {i['owner']} | {i['fix']} |"
                  for i in r["incidents"]]
    if r["guardrail_notes"]:
        lines += ["", "## Guardrail notes", ""] + [f"- {n}" for n in r["guardrail_notes"]]
    if r["findings"]:
        lines += ["", "## Findings", "", "| id | severity | check | problem | url | evidence |", "|---|---|---|---|---|---|"]
        lines += [f"| {f['id']} | {f['severity']} | {f['check']} | {f['problem']} | {f['url']} | {f['evidence']} |"
                  for f in r["findings"]]
    return "\n".join(lines) + "\n"
