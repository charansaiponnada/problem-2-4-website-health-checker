"""Command line entry point.

    python src/main.py check https://aintropy.ai      # check a site, write reports/<site>.md and .json
    python src/main.py check https://aintropy.ai --notify --fail-on high   # send alerts, fail CI on high+
    python src/main.py eval                           # planted-fault eval, writes docs/eval.md
    python src/main.py serve --port 8000              # HTTP API (POST /check)
"""
import argparse
import sys

SEVERITIES = ["low", "medium", "high", "critical"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Website health checker: fast free checks + Claude triage + alerts")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="check one website")
    c.add_argument("url")
    c.add_argument("--max-pages", type=int, default=30)
    c.add_argument("--notify", action="store_true", help="send alerts through the configured connectors")
    c.add_argument("--fail-on", choices=["never", *SEVERITIES], default="never",
                   help="exit with code 1 if any incident is at least this severe (for CI)")
    c.add_argument("--out", default="reports")
    c.add_argument("--no-llm", action="store_true", help="never call Claude, even if CLAUDE_KEY is set")
    e = sub.add_parser("eval", help="planted-fault eval on a local test site")
    e.add_argument("--no-llm", action="store_true")
    s = sub.add_parser("serve", help="start the HTTP API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)

    if a.cmd == "check":
        from healthcheck.workflow import run

        r = run(a.url, max_pages=a.max_pages, notify=a.notify, out_dir=a.out, use_llm=False if a.no_llm else None)
        print(f"{r['status'].upper()}: {r['summary']}")
        for i in r["incidents"]:
            print(f"  [{i['severity']:8}] {i['title']}  ->  {i['action']} ({i['owner']})")
        s = r["stats"]
        print(f"{s['pages_checked']} pages, {s['links_checked']} links in {s['total_seconds']}s | "
              f"reasoning: {r['engine']} ${r['cost_usd']:.4f} | actions: {r['actions']}")
        print(f"report: {a.out}/")
        worst = max((SEVERITIES.index(i["severity"]) for i in r["incidents"]), default=-1)
        return int(a.fail_on != "never" and worst >= SEVERITIES.index(a.fail_on))
    if a.cmd == "eval":
        from healthcheck.evals import run_eval

        m = run_eval(use_llm=False if a.no_llm else None)
        print(f"recall {m['recall']:.0%} | precision {m['precision']:.0%} | false alarms on healthy site "
              f"{m['false_alarms_on_healthy_site']} | {m['findings']} findings -> {m['incidents']} incidents "
              f"({m['engine']}, ${m['cost_usd']:.4f}) | written to docs/eval.md")
        return 0
    import uvicorn

    from healthcheck.api import app

    uvicorn.run(app, host=a.host, port=a.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
