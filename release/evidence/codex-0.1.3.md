```gate-evidence
gate: codex_evidence
commit: 1cc91738c3d94dc6327d94d5e541b6ce98de4052
files_sha256: 5a51ce7d3f75bd3b9f9cc2379706ac9b7bb48470469cfa343d2a2fb6741426f0
date: 2026-12-26
result: pass
```

# The kit in Codex 0.163.0

Run on 26 December 2026 on macOS with `codex-cli 0.163.0` and a login kept only for tests, on the commit above:
`QW_CODEX_EXEC=1 QW_CODEX_AUTH_FILE=<login file> python -m pytest -q -rA -p no:cacheprovider tests/codex`.
84 tests passed and none failed. Three don't apply there: one needs PowerShell, two need Codex 0.171 and 0.173.

Shown, with a model in the loop and stand-ins for TradingView and for our server:
- After the two trust steps (the folder, then the QuantWright entry in `/hooks`), Codex runs the kit's hook, and the hook stops the TradingView call. Without the
  hooks file the same call goes through.
- An unattended session (`codex exec`) with the plugin installed creates a study through the connector.

Shown the same day on Linux, in Codex's own app-server with the hooks trusted and a scripted answer in place of the model
(`tests/codex/test_codex_hidden_run.py`, in the kit since then):
- Codex doesn't start a script over a file whose hidden years are still closed, and gives the agent the way on through `qwk run`. The same script on a copy that ends
  before them runs.

In `codex exec` every TradingView call is refused as unattended before the rule about hidden years is reached; for TradingView that rule is tested outside Codex.
