# What Codex 0.163.0 does with the kit (no model call)

This file records what Codex 0.163.0 did with the kit on 6 December 2026. Newer versions of Codex were not
tested. The scripts of that day aren't in this repository. The empty hooks file named below as
`hooks/codex-none.json` shipped as `hooks/codex.json`. The scripted provider is
`tests/codex/scripted_provider.py`.

- Date: Sun 6 Dec 2026, 18:25–18:35 EET. `codex --version`: `codex-cli 0.163.0` (the installed copy, not upgraded).
- Every run used a temp `HOME` and a temp `CODEX_HOME`; the real `~/.codex` and `/etc` were never read or written.
- Codex ran under `sandbox-exec` with outbound network allowed to loopback only. The plugin's `mcp.json` URL was rewritten to a stub on 127.0.0.1 (`tests/codex/stub_qw_server.py`) in a copy of the tree, so nothing could reach staging or production.
- No model call. Listing used Codex's app-server (`plugin/*`, `hooks/list`, `skills/list`, `mcpServerStatus/list`). Turns used a scripted Responses endpoint on 127.0.0.1 (`model_provider` with `base_url`), so Codex ran its real tool and hook code on scripted tool calls.
- The scripts of these runs are no longer kept. Recorded payloads: `tests/codex/fixtures/*.json` (temp paths replaced by `<LAB>`).

## (a) Does the CLI auto-load the plugin's `hooks/hooks.json`? **Yes.**

After `marketplace/add` (the kit folder) and `plugin/install`, `hooks/list` shows **14** hooks with `source: "plugin"`, `trustStatus: "untrusted"`, commands with `${CLAUDE_PLUGIN_ROOT}` replaced by the plugin cache path. Our 15 Claude Code handlers minus `PostToolUseFailure`, which 0.163 does not know and drops silently. They run only after the user trusts them in `/hooks`; once trusted, Claude-shaped hooks would run on Codex (and `ask` fails open, see below).

With `"hooks": "./hooks/codex-none.json"` (holding `{"hooks": {}}`) in `.codex-plugin/plugin.json`, `hooks/list` shows **0** plugin hooks. Not tested, and not testable here: whether OpenAI's directory review counts that declaration as "containing hooks".

## (b) Skills and MCP entry from the plugin

| `.codex-plugin/plugin.json` | skills (`plugin/read`, `skills/list`) | MCP entry (`plugin/read`, `mcpServerStatus/list`) |
|---|---|---|
| as on 89cf3ec (no pointers) | 37, as `quantwright:<name>` | **none** |
| `"mcpServers": "./mcp.json"` only | 37 | `quantwright` (connected to the stub, tools listed) |
| `"skills": "./skills/"` + `"mcpServers": "./mcp.json"` | 37 | `quantwright` |

So the skills need no pointer (the docs agree: "Portable packages discover skills from the root skills/ directory, so the manifest doesn't need a skills field."); the MCP entry needs `mcpServers`. Our Claude-shaped `mcp.json` (`"type": "http"`) is accepted. Model-facing tool names: `mcp__quantwright__create_study` (namespace `mcp__quantwright`), and that is the hook's `tool_name`.

## (c) Real payloads (fixtures)

- **PostToolUse, `create_study`** (`post_create_study.json`): `tool_name: "mcp__quantwright__create_study"`, `tool_input` = the arguments, `tool_response` = the MCP result object `{content: [...], structuredContent: {...}, isError: false}`. `ingest.parse_response` already reads that shape. The server's answer carries `hold_out` at the top level (`{status, study_id, hold_out: {from}, message, next}`, app `lib/api/tools.ts` `ApiStudyCreated`). The kit's seal guard reads `research_state.hold_out.from`, which the server never sends (its `research_state` is `{lines: [...]}`), so the hold-out is lost on Claude Code too, not only on Codex (B-72's real cause).
- **PreToolUse, apply_patch** (`pre_apply_patch_add.json`, `pre_apply_patch_update.json`): `tool_name: "apply_patch"`, `tool_input.command` = the patch text (`*** Add File: research/notes.md` …). PostToolUse has the same input and a text `tool_response`. Offered as a freeform tool when the model is a GPT-5 family slug.
- **apply_patch through the shell** (`pre_bash_apply_patch_heredoc.json`): `tool_name: "Bash"`, `tool_input.command` = `apply_patch <<'EOF' … EOF`; the file is written and **no PostToolUse** follows.
- **Bash** that exits 3 still gets a PostToolUse (`post_bash_nonzero.json`, `tool_response` = the output string).
- **Stop** (`stop.json`): `stop_hook_active`, `last_assistant_message`. **SessionStart**: `source: "startup"`. Every event carries `permission_mode` (`"default"` in an app-server session with `approval_policy = "on-request"`).

Also shown on 0.163 (same harness): SessionStart plain stdout, PreToolUse `additionalContext` and PostToolUse `additionalContext` all reach the next model request; a JSON `permissionDecision: "deny"` blocks the call (the stub saw nothing); `permissionDecision: "ask"` makes the hook run `failed` ("unsupported permissionDecision:ask") and **the call goes ahead**.

`onFailure` (0.173+) and `commandWindows` keys in a hook entry are accepted by 0.163 and ignored, with no warning, so the kit's hooks file loads on 0.163. There the guards fail closed only through `|| exit 2` (a missing or crashing `qwk` exits 2); that doesn't cover a guard that times out. Codex has `onFailure: block` for that from 0.173, which was not tested here.

## (d) Does Stop honour `continue: false`? **Per turn yes; a loop no.**

- `continue: false` alone: the hook run is `stopped`, the reason shows as a `stop` entry, no further model request.
- `decision: "block"`: the turn continues once with the reason as feedback; the second Stop has `stop_hook_active: true`, as on Claude Code (so H13b's block-once ports).
- Both in one answer: `continue: false` wins (one model request).
- With a thread goal active (Codex's loop), a Stop hook answering `continue: false` every time did **not** stop the loop: 73 turns in 5 s against the scripted endpoint. So stop-budget cannot stop a Codex loop: docs, not a port.

## (e) Managed `/etc/codex/hooks.json` without the trust step: **not testable here.**

0.163 has no switch that moves its system folder (`strings` shows `/etc/codex/{config,requirements,managed_config}.toml`; no `CODEX_*` override), and writing the real `/etc` is off-limits. The app-server schema knows `source: "system"` and `trustStatus: "managed"`, and the docs say managed hooks are "trusted by policy". Test 10 therefore checks only that the lockbox writes the file in a temp root; that Codex then runs it with no `/hooks` step stays UNKNOWN on 0.163.

## Against the plan's decision rule

No contradiction. (a) is yes, so `.codex-plugin/plugin.json` declares `hooks` pointing at an empty file and the Codex hooks ship as the project `.codex/hooks.json` from `qwk lab codex-hook install`. Owner item: whether that empty declaration keeps the directory eligibility.

## Doc quotes checked word for word (6 Dec, raw page text)

All quotes from OpenAI's Codex docs match except these, corrected here and used corrected in `docs/codex-onboarding.md`:

- docs/hooks: "Use "*", "", or omit matcher entirely to match every occurrence of a supported event." (the plan cut it after "occurrence").
- docs/hooks: "Values are startup, resume, clear, compact, and fork" (no full stop on the page).
- docs/hooks: "To add model-visible context without blocking, return hookSpecificOutput.additionalContext:" (a colon, then the example).
- codex/plugins/build (now `developers.openai.com/plugins/build/plugins`): "Portable packages discover skills from the root skills/ directory, so the manifest doesn't need a skills field."
- "Installed plugins can bundle MCP servers in their plugin manifest." is on docs/extend/mcp, not plugins/build.
- "Lifecycle hooks are supported for plugins installed manually in Codex desktop." is on plugins/build, not docs/plugins.
- docs/build-skills: "When false, Codex won't implicitly invoke the skill based on user prompt; explicit $skill invocation still works."
- "Expose custom status lines in /experimental" is a pull-request title (#62387) in the 0.172.0 entry, not a sentence of the notes.
