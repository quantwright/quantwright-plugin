```gate-evidence
gate: codex_evidence
commit: e3ba3e4cdf0e9fa607e6e96137d50646292d395c
files_sha256: ef8d4c2466f3e79a5bbd4e007638a8cd36198499fe774d88e3acb568917c9106
date: 2026-12-26
result: pass
```

# The kit in Codex 0.163.0

Two runs on 26 December 2026 with `codex-cli 0.163.0`:

- **On the commit above, on Linux, without a login:** `python -m pytest -q -p no:cacheprovider tests/codex`. 82 tests passed and none failed. Six were left out: three need a
  login, one needs PowerShell, two need Codex 0.171 and 0.173.
- **On commit d690d82a, on macOS, with a login kept only for tests** (`QW_CODEX_EXEC=1 QW_CODEX_AUTH_FILE=<login file>`), the three with a model in the loop among them. 85 tests passed and none
  failed; three were left out. From there to the commit above only words changed: in the `check` skill, one case of the `learn` skill, `docs/freeze-a-rule.md`, and one Codex test, which now knows
  how a newer Codex words a refusal. The three tests with a login were not run again after that.

Shown with a model in the loop and stand-ins for TradingView and for our server:
- After the two trust steps (the folder, then the QuantWright entry in `/hooks`), Codex runs the kit's hook, and the hook stops the TradingView call. Without the
  hooks file the same call goes through.
- An unattended session (`codex exec`) with the plugin installed creates a study through the connector.

Shown in Codex's own app-server with the hooks trusted and a scripted answer in place of the model (`tests/codex/test_codex_hidden_run.py`):
- Codex doesn't start a script over a file whose hidden years are still closed, and gives the agent the way on through `qwk run`. The same script on a copy that ends
  before them runs.

In `codex exec` every TradingView call is refused as unattended before the rule about hidden years is reached; for TradingView that rule is tested outside Codex.

Codex 0.180.0, the newest that day, on macOS on d690d82a: 86 passed, one left out, one failed for the words of a refusal only; the call was refused. The test has the new words since.
