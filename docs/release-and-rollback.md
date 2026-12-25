# Releasing, and taking a release back

For the maintainer. The kit reaches people in two ways, and each is withdrawn separately:

| | How a release reaches people | How you take it back |
|---|---|---|
| **Python package** (`qwk`) | the `release` workflow uploads it to PyPI after you approve | yank the version on PyPI |
| **Plugin** (Claude Code, Codex) | from this repository's main branch, as soon as its version number changes | put the earlier files back under a higher version number |

The approval stands in front of PyPI only. **For the plugin, the merge to main is the release**, so run the gates before you merge.

## Release
1. On a branch, raise the version in `pyproject.toml`, `quantwright/__init__.py`, `quantwright/lab/common.py` and the plugin manifests, then run `uv lock`. `python release/check_gates.py` names a file you missed. A version number is used once.
2. `python release/rehearse.py <commit> --previous <the wheel people have now> --public`. It uploads nothing. The wheel and the source package are built from the exported public tree, a repository with one commit and no earlier history, never from the private repository. The rehearsal fails if either holds a file that `release/leave-out.json` keeps out.
3. Start the `release` workflow by hand on the branch. That is a rehearsal too. Read what `gates` refuses. Its first job refuses a build that holds a file of `release/leave-out.json`, so it can't pass in the private repository.
4. Merge, and tag that commit `v<version>`. The workflow builds once, tests that file on each system, runs the gates and waits for you.
5. Compare the SHA-256 lines in `build` and `test`, then approve the `pypi` environment. Nothing is uploaded before that.

## Take a bad release back
Do the plugin and the package if both are affected. Keep the text of the problem; step 3 needs it.

1. **Package: yank it, never delete it.** On `https://pypi.org/manage/project/quantwright/releases/`, open Options next to the version, choose Yank and give the reason in one sentence; installers can show it. New installs then get the version before it. A yank can be lifted again. A deletion can't be undone, and it breaks everyone who pinned that version. If there is no earlier version, new installs fail until you release a fixed one.
2. **Plugin: go forward to the old files.** `git revert` the bad change, raise the version (0.2.1 taken back becomes 0.2.2, with 0.2.0's code), run the gates, merge. Don't move main back and don't reuse a number: Claude Code gives people a new copy only when the version differs from the one they have.
3. **Say so.** Write in the release notes on GitHub what was wrong, which versions, and which results are affected. If a figure on a card was wrong, say which figure.
4. Release the fixed version as usual.

## What people see
- **Nothing changes by itself for someone who already has the bad version.** The package stays installed after a yank. The plugin updates by itself only for people who turned that on.
- Package, back to an earlier version: `uv tool install quantwright==<version>`. Forward to the fix: `uv tool upgrade quantwright`; someone who pinned a version installs the new one by name.
- Someone who asks for exactly the yanked version still gets it, usually with a warning.
- Plugin, in Claude Code: `claude plugin marketplace update quantwright`, then `claude plugin update quantwright@quantwright`, then a restart. In Codex: `codex plugin marketplace upgrade`, then add the plugin again.
- Their labs, logs and cards stay where they are. Trying an older version doesn't undo a try that was counted.

## Before the first release
- Every test case of `init`, `my-trades` and `data` (`skills/<name>/evals/cases.json`) has been run in real sessions on the text being released, and every fault found is fixed and its case run again. `release/check_gates.py` doesn't check this; you do. It tests that a skill works, not that it makes an agent better, so the records stay `untested`.
- The repository is public, under the organisation. GitHub offers required reviewers on public repositories; on the Free, Pro and Team plans it doesn't on private ones.
- Settings, Environments, `pypi`: you as required reviewer, and only tags `v*` may deploy. The gates refuse a release without the reviewer.
- PyPI, Publishing: a pending publisher for project `quantwright`, this repository, workflow `release.yml`, environment `pypi`. It doesn't reserve the name; the first upload does.

## Sources
Read on 22 December 2026: [yanking](https://docs.pypi.org/project-management/yanking/) and [deleting](https://docs.pypi.org/project-management/storage-limits/) on PyPI, [PEP 592](https://peps.python.org/pep-0592/), [pending publishers](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/), [plugin updates](https://code.claude.com/docs/en/plugins/host-marketplace), [GitHub environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments).
