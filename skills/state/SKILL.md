---
name: state
description: "Use when the user asks where their research stands, \"where were we\", \"what have I tried\", \"what's next\", or wants to note, park, bring back or retire an idea."
---

# Where the research stands

| Question | Command |
|---|---|
| How many tries, counted by the server and logged here? | `qwk graph count` |
| Tries, hidden years, runs left today, the user's own limits | `qwk lab band` |
| Which ideas, at which stage? | `jq -c 'select((.type == "idea" or .type == "retire" or .type == "cadence") and .source != "tradingview")' research/graph/events.jsonl` (the newest line per study counts) |
| What was tried in one study? | `research/graph/events.jsonl`, and `qwk card --json latest --study <idea>` |
| What is due for review, and what ran since last time? | `qwk debrief --json` |
| Was the log edited? | `qwk graph verify` |
| Is the setup complete? | `qwk doctor` |
| Runs left on QuantWright today | `describe_data` |

The server's count is one that others can rely on; the local log is the user's own.

## Keep the board up to date
- New idea: `qwk lab idea <idea> --note "<the user's one-line description>"`
- Move it: `qwk lab idea <idea> --state <stage> --note "<why, in the user's words>"`. Stages: `idea`, `testing`, `held-out`, `live`.
- Remind: `qwk lab cadence <idea> --every <days>`
- Retire: `qwk lab retire <idea> --reason "<the user's words>"`. It keeps the reason, the tries and whether the hidden years were used; nothing is deleted.
- Note: `qwk keep --note "<the user's note>" --study <idea> --tag <word>`

Notes carry the user's reasons, so ask for them. TradingView results stay out of all of these (our rule; TradingView's terms bar storing them systematically, §27.3).

No measured gain yet from this skill.
