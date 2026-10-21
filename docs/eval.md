# Eval results

A local test site with planted faults, and a healthy copy of it. Run with `python src/main.py eval`.

## Checker agents

| metric | value |
|---|---|
| faults caught (recall) | 9 / 9 = 100% |
| findings that are real faults (precision) | 100% |
| false alarms on the healthy site | 0 |
| run time, healthy / broken site | 0.29 s / 2.56 s (the broken site has a planted 2.5 s page) |
| missed | none |
| unexpected | none |

## Reasoning layer

| metric | value |
|---|---|
| engine | rules |
| findings grouped into incidents | 11 -> 11 |
| findings covered by an incident | 11 / 11 |
| guardrail corrections | 0 |
| cost of this run | $0.0000 |

Claude was not used (CLAUDE_KEY not set), so rules did the grouping. Set CLAUDE_KEY to measure the reasoning layer.
