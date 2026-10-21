# Code

`main.py` is the entry point (`check`, `eval`, `serve`). The package `healthcheck/` follows the workflow:

| Module | Job |
|---|---|
| `checks.py` | plan which pages to check, then every check (all read-only, all in parallel) |
| `triage.py` | reasoning layer: `claude -p` with a JSON schema, guardrails, and a rules fallback |
| `hooks.py` | action layer: Slack, signed webhook, GitHub issues; alerts once per incident |
| `workflow.py` | runs plan -> check -> reason -> act, writes the Markdown and JSON report |
| `api.py` | inbound HTTP API (`POST /check`), token + allowlist |
| `evals.py` | local test site with planted faults, and the eval metrics |
