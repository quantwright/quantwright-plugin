```gate-evidence
gate: windows_hooks
commit: 7e90abff227b5cb87d1de82659ef4daa6de95fdd
files_sha256: a11d4044a2472a29cdebf9480978dec168b6ad626f6acca959c197870a063ed2
date: 2026-12-25
result: pass
check windows-git-bash: pass
check windows-no-git-bash: pass
check linux-bash: pass
```

# The kit's hooks on Windows and Linux

One run of `.github/workflows/windows-hooks.yml`, started by hand on 25 December 2026 on the commit above:
[run 51832465216](https://github.com/quantwright/quantwright-plugin/actions/runs/51832465216). Read from the jobs' logs and the log files the run keeps.

| | windows-git-bash | windows-no-git-bash | linux-bash |
|---|---|---|---|
| Conclusion | success | success | success |
| Runner image | win25-vs2026 20261213.340.1 | win25-vs2026 20261213.340.1 | ubuntu26 20261214.36.1 |
| Python | 3.13.17 | 3.13.17 | 3.13.18 |
| Shell the hooks ran in | Git Bash | PowerShell 7, no `sh` on the path | bash |
| Codex, without a login | codex-cli 0.163.0 | codex-cli 0.163.0 | none |
| Hook tests | 330 passed, 31 left out | 327 passed, 34 left out | 347 passed, 14 left out |
| Every command of hooks/hooks.json, one event each | 0 of 15 failed | 0 of 15 failed | 0 of 15 failed |
| Every command of a lab's .codex/hooks.json | 0 of 10 failed | 0 of 10 failed | 0 of 10 failed |
| The same hooks with no `qwk` anywhere, decisions checked | 0 of 8 failed | 0 of 8 failed | 0 of 8 failed |
| `qwk doctor` with the network shut off | passed | passed | passed |

Each job built the package from this commit and installed it, as a user would.

## What was left out

- On Windows: tests whose stand-in for `qwk` or `uv` is a shell script, tests of links, POSIX file rights and file names Windows doesn't allow, and,
  without Git, the three that make a git repository.
- Everywhere: tests that need Codex on macOS, features of Codex 0.171.0 and 0.173.0, and the tests that make model calls and need a Codex login.
