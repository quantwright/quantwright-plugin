```gate-evidence
gate: codex_evidence
commit: 5d629ed9177dc713b7a933cbfa93b935682f286f
files_sha256: 247f654adb9db9d058774fa17708769e1a1d78ccd4c2f180de3f03ad9ea8413a
date: 2026-12-25
result: pass
```

# The kit in Codex 0.163.0

Run on 25 December 2026 on macOS with `codex-cli 0.163.0` and a login kept only for tests, on exactly the hooks, skills, templates and lab files named above:
`QW_CODEX_EXEC=1 QW_CODEX_AUTH_FILE=<login file> python -m pytest -q -rA -p no:cacheprovider tests/codex/test_codex.py tests/codex/test_codex_exec_e2e.py`.
All 32 tests passed, none was left out. The same tests also passed on the two versions before it.

Shown, with a model in the loop and stand-ins for TradingView and for our server:
- After the two trust steps (the folder, then the QuantWright entry in `/hooks`), Codex runs the kit's hook, and the hook stops the TradingView call. Without the
  hooks file the same call goes through.
- An unattended session (`codex exec`) with the plugin installed creates a study through the connector.

Not shown: that the rule about hidden years itself fires inside Codex. In `codex exec` every TradingView call is refused as unattended before that rule is reached;
the rule is tested outside Codex.
