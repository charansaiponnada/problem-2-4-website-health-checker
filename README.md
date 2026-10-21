# Website Health Checker (Problem 2.4 / Task 9)

Checks that a website is healthy, decides what matters, and tells the right system. Fast free checks run first,
in parallel. Claude (`claude -p`) is called only when something is wrong, to group problems by root cause and pick
an action. A healthy site costs **$0**. Checking aintropy.ai (15 pages, 56 links) takes about **2 s** from a server
(GitHub Actions) and 7-8 s from a home connection.

- **Write-up (2 pages):** [docs/summary.pdf](docs/summary.pdf)
- **Eval results:** [docs/eval.md](docs/eval.md) · **Real report on aintropy.ai:** [docs/example-report-aintropy.md](docs/example-report-aintropy.md)
- **Diagrams (draw.io):** [docs/diagrams/](docs/diagrams/)

![Workflow](docs/diagrams/workflow.png)

## What "healthy" means

| Area | What is checked | Why it matters |
|---|---|---|
| Up and fast | every page in the sitemap and homepage links answers, under 2 s | visitors leave slow or broken sites |
| HTTPS | certificate valid for 30+ days, http:// redirects to https:// | an expired certificate takes the whole site down |
| Security headers | HSTS, Content-Security-Policy, X-Content-Type-Options, clickjacking protection, no server version | basic protection against common attacks |
| Links and files | every link, image, script and stylesheet on the checked pages | broken links lose visitors; broken files break pages |
| SEO and accessibility | title, meta description, `<html lang>`, image alt text | search ranking, screen readers |
| Site files | robots.txt, sitemap.xml | search engines find the pages |
| Email | SPF and DMARC records (only if the domain receives mail) | mail from the company does not land in spam |

## Run

```bash
pip install -r requirements.txt
python src/main.py check https://aintropy.ai      # writes reports/aintropy.ai.md and .json
python src/main.py eval                           # planted-fault eval, writes docs/eval.md
python -m pytest -q                               # 16 tests, offline
```

```
DEGRADED: 6 findings in 5 groups. Worst: missing HSTS header (medium).
  [medium  ] missing HSTS header  ->  open_ticket (security)
  [low     ] no DMARC record  ->  ignore (devops)
  ...
15 pages, 56 links in 8.01s | reasoning: rules $0.0000 | actions: [dry-run]
```

Set `CLAUDE_KEY` to turn on the reasoning layer. Without it, simple rules group the findings and everything else works.

## Connect it to other systems

**In:** anything can start a check.

| Hook | How |
|---|---|
| Schedule | GitHub Actions ([.github/workflows/health-check.yml](.github/workflows/health-check.yml)), cron, Kubernetes CronJob |
| CI / deploy pipeline | `python src/main.py check URL --fail-on high` exits with 1, so a bad deploy can be stopped |
| Any system over HTTP | `python src/main.py serve`, then `POST /check {"url": "..."}` with a bearer token |

**Out:** each connector is off until you set its environment variable, and nothing is sent without `--notify`.

| Variable | What it does |
|---|---|
| `CLAUDE_KEY` | turns on the reasoning layer (`claude -p`) |
| `SLACK_WEBHOOK_URL` | posts new and resolved incidents to a Slack channel |
| `WEBHOOK_URL` + `WEBHOOK_SECRET` | posts JSON to any system (PagerDuty, Teams, n8n, Zapier, your API), signed with HMAC-SHA256 in `X-Signature-256` |
| `GITHUB_TOKEN` + `GITHUB_REPO` | opens one GitHub issue per new incident, never duplicates (`GITHUB_API_URL` for GitHub Enterprise) |
| `HEALTHCHECK_API_TOKEN` + `ALLOWED_TARGETS` | protect the HTTP API: bearer token, and only these hostnames may be checked |

An incident alerts **once** when it appears and once when it is resolved, not on every run.

## Deploy

- **GitHub Actions (free):** add the secrets you want, then run the workflow (or uncomment the schedule). It also builds the Docker image.
  Verified: [this run](https://github.com/charansaiponnada/problem-2-4-website-health-checker/actions/runs/39543316973) passed the tests, checked aintropy.ai in 2.0 s, and built and ran the Docker image.
- **Docker:** `docker build -t health . && docker run -e CLAUDE_KEY health check https://aintropy.ai`, or run it with no arguments for the HTTP API on port 8000.
- **Anywhere with Python:** a cron line running `python src/main.py check URL --notify`.

## Guardrails

- **Read-only:** only GET and HEAD. No forms, no logins. Respects robots.txt. 10 connections at most, 10 s timeouts, page and link caps.
- **Claude sees findings, never page text**, so a web page cannot inject instructions. Its answer must match a JSON schema.
- **Rules have the last word:** Claude can make an incident more urgent, never less. A critical finding always pages someone. Made-up finding ids are removed, and anything Claude leaves out is added back. The site status comes from the facts, not from Claude.
- **Spend cap:** one Claude call per run, small model, `--max-budget-usd 0.05`, skipped entirely when the site is healthy.
- **Secrets** come only from environment variables and are never logged. Webhooks must use https. The HTTP API needs a token and an allowlist, so it cannot be used to scan other sites or internal hosts.
- **If Claude fails**, rules take over and the run still finishes.

## Layout

```
src/main.py                  command line: check / eval / serve
src/healthcheck/checks.py    checker agents: plan pages, then all the checks
src/healthcheck/triage.py    reasoning layer: claude -p, guardrails, rules fallback
src/healthcheck/hooks.py     action layer: Slack, signed webhook, GitHub issues, alert-once state
src/healthcheck/workflow.py  plan -> check -> reason -> act -> report
src/healthcheck/api.py       inbound HTTP API
src/healthcheck/evals.py     local test site with planted faults + metrics
tests/                       16 tests (a fake `claude` tests the guardrails without a real key)
```
