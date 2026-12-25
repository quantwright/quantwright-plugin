# The hooks reference, read against the kit

```gate-evidence
gate: hooks_reference_reread
commit: 478951954f6803efd05095b32a989fd4efce6ce5
files_sha256: c3169b5420a2aa3fb91302a7f5eeedc31e0c356b87796f093073e570efb30bac
date: 2026-12-25
result: pass
```

Read on 24 December 2026: https://code.claude.com/docs/en/hooks (its Markdown, 308,575 bytes) and https://developers.openai.com/codex/hooks
(49,498 bytes), against `hooks/hooks.json`, `hooks/README.md`, `templates/codex/` and the hook code in `quantwright/lab/`.

| What the page says | The kit |
|---|---|
| Windows without Git Bash: a PreToolUse hook in shell form that breaks can stop the call when `onFailure` is unset. The field needs Claude Code 2.1.295, and 2.1.328 for `mcp_tool` hooks | Each of the five PreToolUse entries sets `"onFailure": "continue"`. The plugin asks for 2.1.328 or later, and has no `mcp_tool` hook |
| SessionStart starts from `startup`, `resume`, `clear`, `compact` or `fork` (Claude Code and Codex) | All five are matched, on both |
| A matcher with other characters than letters, digits, `_`, `-`, spaces, `,` and `\|` is a regular expression, open at both ends | The kit's patterns carry `^` and, where the whole name counts, `$` |
| `timeout` is in seconds. A PreToolUse command that reaches it lets the call go on | Set on every entry (10 to 600), and the README says the hooks let the call go on |
| PreToolUse decides in `hookSpecificOutput` (`permissionDecision`, `permissionDecisionReason`); `decision` at the top level is out of date there | Used that way; no hook answers `allow` |
| PostToolUse and Stop take `decision: "block"` with a `reason`; `stop_hook_active` says a Stop hook already sent the agent back | Used that way (`artifact-check`, `h13b`) |
| PowerShell gets the variables of `CLAUDE_ENV_FILE` only when every line is a plain assignment | The README says so for the `venv` hook |
| `/plan` enters plan mode when a hook's matcher holds `ExitPlanMode` | The README says so for `h13` |
| In a `-p` run where nobody can answer, a hook's `ask` becomes a refusal, and the agent reads the reason | The README says so for `h1-pre` |
| Codex: hooks run once they are reviewed and trusted; `ask` isn't supported there | Lab hooks for Codex deny or add a note, and the onboarding page names the trust step |

New on the page since the reading of 17 December: a `Bash` matcher also runs for commands of the Monitor tool (2.1.314 and later). The kit's Bash hook then
gets a Bash call, which it handles as any other. No change was needed.

Read for 6ad4215. The one change to hook code since then lets the `inbox` hook also look at raw files of tables that aren't bars. It uses nothing new from either page.
Since then the `inbox` hook also compares files named outside qwk's folders with the raw files, and cuts a shell command outside quotes. It reads the same
input fields (`tool_name`, `tool_input`, `cwd`) and gives the same `deny` as before, so nothing new from either page is used.
