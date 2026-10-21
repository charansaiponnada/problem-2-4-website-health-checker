"""Eval: run the checker against a local test site with known, planted faults, and against a healthy copy.

Metrics: faults caught (recall), findings that are real (precision), false alarms on the healthy site,
run time, and for the reasoning layer: grouping, coverage, guardrail corrections and cost.
"""
from __future__ import annotations

import asyncio
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import triage
from .workflow import run_checks

# Planted faults in the broken site: (check that should catch it, path where it shows up).
EXPECTED = {
    ("availability", "/about"),  # page returns HTTP 500
    ("availability", "/old-page"),  # listed in the sitemap, returns 404
    ("speed", "/slow"),  # takes 2.5 s
    ("links", "/missing-page"),  # broken link on the homepage
    ("links", "/img/broken.png"),  # broken image
    ("seo", "/blog"),  # no <title>
    ("accessibility", "/"),  # image without alt text
    ("security", "/"),  # no CSP, no X-Content-Type-Options
    ("site", "/robots.txt"),  # robots.txt missing
}


def html(title: str, body: str) -> str:
    head = f"<title>{title}</title>" if title else ""
    return (f'<!doctype html><html lang="en"><head>{head}<meta name="description" content="A test page"></head>'
            f"<body>{body}</body></html>")


def routes(broken: bool, base: str) -> dict:
    """path -> (status, content type, body, delay seconds)"""
    home = '<a href="/about">About</a> <a href="/blog">Blog</a> <a href="/slow">Slow</a> <img src="/img/logo.png" alt="logo">'
    if broken:
        home += ' <a href="/missing-page">Old</a> <img src="/img/broken.png">'
    sitemap_paths = ["/", "/about", "/blog", "/slow"] + (["/old-page"] if broken else [])
    sitemap = "<urlset>" + "".join(f"<url><loc>{base}{p}</loc></url>" for p in sitemap_paths) + "</urlset>"
    r = {
        "/": (200, "text/html", html("Home", home), 0),
        "/about": (500, "text/html", "server error", 0) if broken else (200, "text/html", html("About", "hi"), 0),
        "/blog": (200, "text/html", html("" if broken else "Blog", "posts"), 0),
        "/slow": (200, "text/html", html("Slow", "zzz"), 2.5 if broken else 0),
        "/img/logo.png": (200, "image/png", "png", 0),
        "/sitemap.xml": (200, "application/xml", sitemap, 0),
    }
    if not broken:
        r["/robots.txt"] = (200, "text/plain", f"User-agent: *\nDisallow: /private\nSitemap: {base}/sitemap.xml", 0)
    return r


def serve(broken: bool) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def version_string(self):
            return "test-site"

        def log_message(self, *args):
            pass

        def do_HEAD(self):
            self.do_GET(body=False)

        def do_GET(self, body=True):
            status, ctype, text, delay = routes(broken, base).get(self.path, (404, "text/plain", "not found", 0))
            time.sleep(delay)
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            if not broken:
                self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
                self.send_header("X-Content-Type-Options", "nosniff")
            data = text.encode()
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if body:
                self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, base


def check_site(broken: bool):
    server, base = serve(broken)
    try:
        start = time.perf_counter()
        findings, _ = asyncio.run(run_checks(base + "/"))
        return findings, time.perf_counter() - start, base
    finally:
        server.shutdown()


def run_eval(use_llm: bool | None = None, out: str | Path | None = "docs/eval.md") -> dict:
    healthy, healthy_s, _ = check_site(broken=False)
    broken, broken_s, base = check_site(broken=True)
    got = {(f.check, urlparse(f.url).path or "/") for f in broken}
    real = [f for f in broken if (f.check, urlparse(f.url).path or "/") in EXPECTED]
    result = triage.triage(base, broken, use_llm)
    m = {
        "faults_planted": len(EXPECTED), "faults_caught": len(EXPECTED & got),
        "recall": len(EXPECTED & got) / len(EXPECTED),
        "precision": len(real) / len(broken) if broken else 0.0,
        "false_alarms_on_healthy_site": len(healthy),
        "seconds_healthy": round(healthy_s, 2), "seconds_broken": round(broken_s, 2),
        "missed": sorted(EXPECTED - got), "unexpected": sorted({k for k in got if k not in EXPECTED}),
        "engine": result["engine"], "findings": len(broken), "incidents": len(result["incidents"]),
        "covered": len({i for inc in result["incidents"] for i in inc["finding_ids"]}),
        "guardrail_notes": result["guardrail_notes"], "cost_usd": result["cost_usd"],
    }
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(to_markdown(m), encoding="utf-8")
    return m


def to_markdown(m: dict) -> str:
    lines = [
        "# Eval results", "",
        "A local test site with planted faults, and a healthy copy of it. Run with `python src/main.py eval`.", "",
        "## Checker agents", "",
        "| metric | value |", "|---|---|",
        f"| faults caught (recall) | {m['faults_caught']} / {m['faults_planted']} = {m['recall']:.0%} |",
        f"| findings that are real faults (precision) | {m['precision']:.0%} |",
        f"| false alarms on the healthy site | {m['false_alarms_on_healthy_site']} |",
        f"| run time, healthy / broken site | {m['seconds_healthy']} s / {m['seconds_broken']} s "
        "(the broken site has a planted 2.5 s page) |",
        f"| missed | {', '.join(map(str, m['missed'])) or 'none'} |",
        f"| unexpected | {', '.join(map(str, m['unexpected'])) or 'none'} |",
        "", "## Reasoning layer", "",
        "| metric | value |", "|---|---|",
        f"| engine | {m['engine']} |",
        f"| findings grouped into incidents | {m['findings']} -> {m['incidents']} |",
        f"| findings covered by an incident | {m['covered']} / {m['findings']} |",
        f"| guardrail corrections | {len(m['guardrail_notes'])} |",
        f"| cost of this run | ${m['cost_usd']:.4f} |",
    ]
    lines += [f"\n- {n}" for n in m["guardrail_notes"]]
    if m["engine"] != "claude":
        lines += ["", "Claude was not used (CLAUDE_KEY not set), so rules did the grouping. "
                      "Set CLAUDE_KEY to measure the reasoning layer."]
    return "\n".join(lines) + "\n"
