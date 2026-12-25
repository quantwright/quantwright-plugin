# The kit's Codex hook under Codex 0.163.0

- Date: Sun 6 Dec 2026. `codex --version`: `codex-cli 0.163.0`.
- Command for each run: `QW_CODEX_EXEC=1 QW_CODEX_AUTH_FILE=<a Codex auth file> PYTHONPATH=<checkout> python -m pytest tests/codex/test_codex.py -k exec`. The test copies the login into its temp `CODEX_HOME` (0600) and deletes it in a `finally`.

## Why an earlier run failed

Codex reads a project's `.codex/hooks.json` only in a trusted folder, and runs it only after the entry is trusted in `/hooks`. Codex's own app-server `hooks/list` (no model call) on a fresh `CODEX_HOME`: folder not trusted, no hook listed; folder trusted, hook listed `untrusted`; entry trusted, `trusted`. The old test's `--dangerously-bypass-hook-trust` covers only the second step, so the hook never ran. The exec tests now do both steps through the app-server (the entries the folder prompt and `/hooks` save in config.toml) and drop the flag. A `qwk` shim keeps the guard's exit code and stderr in `hook.log`.

## The three exec runs

| Run | Time (EET) | Hook test | Control (no hooks file) |
|---|---|---|---|
| 1 | 15:30 | FAILED, harness only (below) | PASSED |
| 2 | 15:31 | PASSED | PASSED |
| 3 | 15:34 | PASSED | PASSED |

Run 1 was a harness failure, not a guard failure. The hook ran and denied: `hook.log` held `exit=2`, and the stub saw no call (the `not log.exists()` assertion passed). The logged guard reason was: "this session runs without approvals (bypassPermissions)". `codex exec` sends `permission_mode` `bypassPermissions`, so the guard's unattended rule denied before the seal rule was reached. The test then required the "hidden years" text and failed on that. The assertion now accepts either guard reason; nothing else changed between runs 1 and 2.

After each run, `find <temp base> -name auth.json` printed nothing.

## What this shows, and what it does not

- Shown: after the two one-time trust steps, Codex 0.163.0 runs the kit's hook, and the hook blocks the TradingView call; without the hooks file the same call goes through.
- Not shown: that the hidden-years rule fires inside Codex. Under `codex exec` every TradingView call is denied as unattended, so the seal rule is never reached there.
- The hidden-years check is tested outside Codex (`test_tv_codex_denies_when_the_seal_guard_fails_and_passes_with_it`), and not yet in an interactive Codex session.

## In short

Tested in Codex 0.163.0 (`codex exec`): after two one-time steps (trust the folder when Codex asks, then trust the QuantWright entry in /hooks), the hook runs and blocks TradingView calls. Unattended `codex exec` blocks every TradingView call; the hidden-years check itself is tested outside Codex, not yet in an interactive Codex session.
