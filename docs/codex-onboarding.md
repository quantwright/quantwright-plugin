# QuantWright on Codex

Codex: instructions and skills; some local checks; limits are server-side. Tested with Codex 0.163.0 (`release/evidence/codex-0.163-step0.md`), not yet with a newer one. Where a part needs a newer Codex, it says so below.

Guards are weaker on Codex; the server-side limits are the same.

## What you get

- The plugin's 12 skills (`$quantwright:<name>`, or `/skills`), and QuantWright's connector from the plugin (`mcp.json`, which names the scopes Codex asks for). Sign in once with `codex mcp login quantwright`, then check that `codex mcp list` shows OAuth for quantwright; if it still says Not logged in, run the login again. No key goes in a file.
- The lab's hooks, a best-effort extra you install by hand; the core workflow (skills, the connector, the server's counts and limits) works without them. `qwk lab codex-hook install` writes `.codex/hooks.json` in the lab. They run the kit's `hookrun.py`, which runs `qwk hook <name> --codex` (the two guards before an MCP call need no `qwk`): the TradingView guard (unattended runs and the hidden years; the daily count is a note), a check for TradingView's data before a call to QuantWright (`h2`) and in saved files (`h3`, on `apply_patch` and on `apply_patch` run through the shell), the local log of QuantWright's own results (`h6`), the lab digest at session start (`h8`), the TradingView run log (`h9`), the code-edit version and lint (`h10`), the figures check when a reply ends (`h13b`), the inbox, the learning reveal and the artifact check.
- Hooks on Codex come only through `qwk lab codex-hook install`. The Codex directory package has no hooks: no `hooks/` folder and no `hooks` key in its manifest. A copy installed from the repository points `hooks` at an empty file (`hooks/codex.json`), so Claude Code's `hooks/hooks.json` does not load either.

## The settings Codex needs from you

`qwk lab codex-hook install` prints these lines. Copy them into `~/.codex/config.toml` yourself; the kit never edits it.

```toml
approval_policy = "on-request"            # at the top of the file, before any [table]

[mcp_servers.<your TradingView server>]   # its own table: add this line
default_tools_approval_mode = "prompt"    # Codex asks you before every TradingView tool
```

If installing the plugin ends with "failed to activate plugin cache entry: Directory not empty", Codex installed it twice at the same moment, because your settings already named it. Install it again.

In an unattended run (`codex exec`), Codex runs studies and backtests and refuses what needs a person: the test on the hidden years and deleting a study. Do those in a normal session.

Without the plugin, add QuantWright's connector yourself:

```toml
[mcp_servers.quantwright]
url = "https://quantwright.com/api/mcp"
scopes = ["openid","profile","email","offline_access"]
```

Then run `codex mcp login quantwright` and check that `codex mcp list` shows OAuth for quantwright; if it still says Not logged in, run the login again. Don't run `codex mcp add quantwright` afterwards: it replaces the block and drops the scopes line.

Already ran `codex mcp add`? Run `codex mcp login quantwright --scopes openid,profile,email,offline_access`.

The kit's notice, as both commands print it: "This kit is built to keep TradingView's data on your screen: it checks for it before saving a file or calling QuantWright. It can't recognise a result you paste in yourself or bring from an earlier session. When you approve a plan, the kit saves a fingerprint of that plan on this computer, so you can register it later."

## Trust the folder, then the hook (two steps, once)

If you accept the optional `.codex/hooks.json` that `$quantwright:init` offers, Codex will not run it until you have done both steps. Do this once per project, in this order, with `qwk` installed first:

1. Open the project in Codex and answer yes when Codex asks whether to trust this folder. Codex does not even read `.codex/hooks.json` in a folder you have not trusted.
2. Type `$quantwright:init` and say yes to its Codex line. It writes the lab files (`qwk lab init --apply`, the guard), then tells you to type `qwk lab codex-hook install --server <name>` (or `qwk lab codex-hook install --no-tradingview`) in your own terminal, in the project folder, because Codex's sandbox can't write the project's `.codex` folder. Type it there.
3. Start Codex again in that folder. Type `/hooks`.
4. Review the QuantWright entries (they run the kit's `hookrun.py`), then trust them. If no entry is listed, step 1 or 2 was skipped.

Until you do both, the hooks do not run, Codex shows no error, and the TradingView approval setting is the only guard. If the hook file changes, Codex skips it again until you trust it again in `/hooks`.

The lockbox (`lockbox/quantwright-lockbox.py install --codex`, run with sudo) writes the TradingView guard as a managed hook (`/etc/codex/hooks.json`), which Codex's docs say is trusted by policy, with no `/hooks` step. That has not been checked on a real Codex: it needs a system folder.

## Hooks copied into settings run twice

If you install the plugin and also copy its hooks into your own settings file, each hook runs twice. Use one or the other. The plugin's hooks are listed in `hooks/README.md`.

## The count band in Codex's footer (Codex 0.171 or later)

Codex's custom status line comes from an MCP provider. `qwk lab band mcp` is one: run `codex mcp add quantwright-band -- qwk lab band mcp`, turn on Custom status line in `/experimental`, restart Codex, then pick QuantWright in `/statusline`. `qwk lab band install` prints the same steps. Older Codex has no custom status line.

## What Codex does not get

- **Slash commands:** use `$quantwright:<name>` or `/skills`.
- **`h13` (plan mode as pre-registration):** Codex has no plan-mode tool for a hook to see. Pre-register with `create_study`'s `decision_text`.
- **Ask:** no Codex hook answers ask (Codex would run the call). The TradingView count, used up or not, is a note, and Codex's own `default_tools_approval_mode = "prompt"` asks you; the session start says so when that setting is missing. Two stops are a deny: a TradingView backtest over the hidden years, and any TradingView call in a session without approvals.
- **Every hook fails open:** the TradingView guard and `h2` run the kit's own files with the standard library only (`python3`, no `qwk` needed). If one can't run, times out (30 s) or crashes, the call goes ahead with one line on stderr; their own denies still deny. Every other hook fails open the same way: if it can't run (no `qwk`, a crash, `qwk` taking over 25 s), the call or edit goes ahead unchecked with one line on stderr. Their own decisions still hold: a deny, the figures check's block, a bad card figure the artifact check finds.
- **Subagent tool limits:** Codex custom agents can't enforce them ("don't create a read-only sandbox"), so the kit's three subagents are Claude Code only.
- **The output style and the Pine LSP:** Codex has neither.
- **Path rules:** Codex has no `.claude/rules/`; their key lines are in the lab's `AGENTS.md` block.
- **Failed TradingView calls:** Codex has no `PostToolUseFailure`, so a TradingView call that fails may not be counted (unknown whether Codex sends a PostToolUse for a failed MCP call).
- **Windows:** the hooks are tested in CI with Codex 0.163.0, which normally starts them in PowerShell. If it falls back to cmd.exe, they do nothing; the two guards need a working `python3`.
