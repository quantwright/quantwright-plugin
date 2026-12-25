# The kit's hooks under Codex 0.163.0 in CI (Linux and Windows)

- Workflow `.github/workflows/windows-hooks.yml`, repo quantwright/kit. `codex --version` on both Windows legs: `codex-cli 0.163.0` (`C:\npm\prefix\node_modules\@openai\codex\...\codex.exe`). The linux-bash leg has no Codex, by design.
- Sources: the two workflow runs below, read with `gh run view`. They ran in the private repository the kit was built in, so their links don't open for others.
- This file backs the "in CI on Linux and Windows" half of the README's line about hooks. `codex-b67.md` is the local macOS run (`codex exec`, the model-call arm).
- Now the Codex deny is exit 0 + JSON (`codex-b67.md`, which records `exit=2`, predates it).

## The two runs

| Run | Event, ref | Head SHA | Conclusion |
|---|---|---|---|
| [50382845471](https://github.com/quantwright/kit/actions/runs/50382845471) | push, `s/k8-windows` | 70296bcbe561ac0791896843d6dfed68a8b5ea53 (tip of s/k8fix) | success |
| [50392037835](https://github.com/quantwright/kit/actions/runs/50392037835) | workflow_dispatch, `s/lever-a` | 4203aa2911c2f053526ff6520dce9e4f3094e0be (s/k8fix merged into s/lever-a, with R8) | success |

| Leg | Run 50382845471 | Run 50392037835 |
|---|---|---|
| windows-latest, windows-git-bash | success: 243 passed, 16 skipped | success: 235 passed, 16 skipped |
| windows-latest, windows-no-git-bash | success: 243 passed, 16 skipped | success: 235 passed, 16 skipped |
| ubuntu-latest, linux-bash | success: 250 passed, 9 skipped | success: 242 passed, 9 skipped |

The 8 fewer passes in the second run are the tests that went with the holdout hook (b228f75): `tests/kitfix/test_ks1_holdout_hook.py` (3), the holdout case of `tests/kitfix/test_ksh_matcher.py` over four server names (4), and the `[holdout]` case in `tests/k2/test_k2_hooks.py` (1). The skip lists are the same in both runs.

## Codex-binary tests that ran on both Windows legs, in both runs

pytest ran with `-q -rs`, so passed tests are not listed by name. These four need the `codex` binary, are on neither Windows leg's skip list, and each job had 0 failures, so they ran and passed:

- `tests/codex/test_codex_port.py:229` `test_11_codex_lists_37_skills_and_the_quantwright_mcp_entry_and_none_of_claudes_hooks`
- `tests/codex/test_codex.py:276` `test_codex_reads_the_connector_and_approval_snippet`
- `tests/codex/test_codex.py:353` `test_codex_runs_the_lab_hook_only_after_both_trust_steps`
- `tests/codex/test_codex_no_ask.py:135` `test_codex_session_with_approval_policy_never_has_its_tradingview_call_blocked` (a scripted provider on 127.0.0.1, no model call)

On linux-bash all four skip ("the codex binary is not installed here").

## Not covered by these runs

- The `QW_CODEX_EXEC` model-call arm, `tests/codex/test_codex.py:428` and `:444`: skipped on every leg (it needs a Codex login). `codex-b67.md` records it run locally on macOS.
- Codex 0.171.0 and 0.173.0 features, `tests/codex/test_codex_port.py:255` (onFailure, 0.173.0) and `:291` (status lines from an MCP provider, 0.171.0): skipped on 0.163.0.
