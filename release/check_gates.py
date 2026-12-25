# SPDX-License-Identifier: MIT
"""Refuse a kit release unless each gate's evidence says it passed, on the kit being released.

A file that only exists proves nothing, so every gate reads its evidence. A gate fails when the evidence
  - was made on another kit: the files it speaks for (SPEAKS_FOR) differ from the ones being released;
  - says anything but `pass`: fail, skipped, pending, not run, in its result, in one of its checks or in a status cell;
  - is dated before the last change to the files it speaks for, or in the future;
  - leaves one of these out.

A Markdown evidence file starts with this block. `--block GATE` prints it for the current commit, with `pending` results:

    ```gate-evidence
    gate: windows_hooks
    commit: <the full commit it was made on>
    files_sha256: <hash of the files it speaks for; the same in the private and the public repository>
    date: 2026-12-22
    result: pass
    check windows-git-bash: pass
    ```

Text under a heading `## History (not evidence)` isn't read. The two JSON files (the Lens compile, the ledger) have their
own fields, checked below. Usage: python release/check_gates.py [EVIDENCE_DIR] [--tag vX.Y.Z]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitid import Kit  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

GATES = {
    "lens_verified": "lens_verified.json",
    "budget_report": "budget-report.md",
    "ledger_7_days": "ledger-7-days.json",
    # One green run of .github/workflows/windows-hooks.yml on a Windows runner, both legs (with and
    # without Git Bash), before the kit launch (not alpha). Every Windows sentence in the docs rests on it.
    "windows_hooks": "windows-hooks.md",
    # re-read the hooks reference (https://code.claude.com/docs/en/hooks) for the onFailure versions
    # before launch (v2.1.295+, v2.1.328+ for mcp_tool hooks, as quantwright/hookgate.py and hooks/README.md say).
    "hooks_reference_reread": "hooks-reference-reread.md",
}

# lens_verified.json counts only while its file_sha256 is the SHA-256 of the file its "file" field
# names (this one when it names none): evidence for older bytes doesn't pass.
LENS_FILE = "lens/fixtures/expected/s01_sma_cross.out.pine"

# The files each gate's evidence speaks for. ("",) is the whole kit: one changed file, and the evidence is for another kit.
SPEAKS_FOR = {
    "budget_report": ("skills/", "agents/", "hooks/", "output-styles/", "templates/lab/", ".claude-plugin/plugin.json", "mcp.json",
                      "quantwright/lab/"),
    "windows_hooks": ("",),
    "hooks_reference_reread": ("hooks/", "templates/codex/", "quantwright/hookgate.py", "quantwright/lab/"),
    "codex_evidence": ("hooks/", "skills/", "templates/codex/", ".codex-plugin/", "quantwright/hookgate.py", "quantwright/lab/"),
}
# Checks that must each say pass, by name.
CHECKS = {"windows_hooks": ("windows-git-bash", "windows-no-git-bash", "linux-bash")}
LEDGER_DAYS = 7
LEDGER_AGE = 14  # days since the last day of the record; an older one says nothing of the server a release meets

# Gates dropped, with the reason. published_eval returns if any comparison claim is made.
DROPPED = {
    "published_eval": "no comparison claim in the kit README/listing",
    "lift_report": "Ruled 21 December, applied 23 December: none of the skills tested in December has a recorded proven gain, and "
                   "no public text claims one. It returns as a gate if we ever claim a gain in public.",
    "miss_rate_report": "Ruled 21 December, applied 23 December: the spec's test assumes a study is graded on its own count; the "
                        "server uses at least the larger of that and the tries on that market in the last 30 days.",
    "skills_measured": "Ruled 21 December, applied 23 December: it protected our process, not the user, and every skill and the "
                       "README say that no gain was measured. data (under its old name data-adapter, 13 December) usually started "
                       "when it should and showed no gain; the test couldn't tell a deliberately broken version apart either, so it proves "
                       "nothing in either direction, and the text has changed since. init and my-trades have no earlier result.",
}
# The README is updated in the release commit (published, install line, tested status).
README_UNPUBLISHED = ("the PyPI package is not published", "not yet published to PyPI")
# The README names the Codex version a recorded QW_CODEX_EXEC=1 run used. The evidence is a
# release/evidence/codex-*.md that says `codex-cli <that version>`; a file marked "**Superseded by codex-...md**" is skipped.
# "with Codex <ver>" names a version too (README: "... with Claude Code and with Codex 0.163.0.").
README_CODEX_VERSION = re.compile(r"(?:[Tt]ested in(?:side)?|with) Codex v?(\d+(?:\.\d+)+)")
SUPERSEDED = re.compile(r"^\*\*Superseded by `?codex-[\w.\-]+\.md", re.M)
# The gate schedule, and the gates each entry covers.
SCHEDULE = {
    "budget": ["budget_report"],
    "hooks re-read": ["hooks_reference_reread"],
    "ledger_7_days": ["ledger_7_days"],
    "Windows": ["windows_hooks"],
    "lens_verified": ["lens_verified"],
}


BLOCK = re.compile(r"\A(?:# [^\n]*\n\s*)?```gate-evidence\n(.*?)\n```", re.S)
HISTORY = re.compile(r"^## History \(not evidence\)\s*$", re.M)
# a table cell, or a line's "Status:" / "Result:", that says the thing did not pass
NOT_PASSED = re.compile(r"(?:\|\s*|^[-* ]*(?:status|result|outcome|verdict)\**:\s*)[*_`]*"
                        r"(fail(?:ed|s|ure)?|error|skipped|pending|not (?:run|yet|tested|measured)|to ?do|tbd|blocked)\b", re.I | re.M)


def _date(text: object) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def date_problem(text: object, kit: Kit, files: tuple[str, ...], commit: str) -> str | None:
    """The evidence's day against the last change of its files. Where this repository doesn't hold the evidence's commit (the
    public one starts with a fresh history), files_sha256 is the check, and there is no earlier day to compare with."""
    day = _date(text)
    if day is None:
        return "names no date"
    if day > dt.date.today():
        return f"is dated {day}, in the future"
    changed = kit.changed_on(files) if kit.has(commit) else None
    return f"is dated {day}, before the files it speaks for last changed ({changed})" if changed and day < changed else None


def block(text: str) -> dict[str, str]:
    m = BLOCK.match(text)
    return dict(tuple(p.strip() for p in line.split(":", 1)) for line in m[1].splitlines() if ":" in line) if m else {}


def markdown_problem(gate: str, text: str, kit: Kit) -> str | None:
    """Why this evidence doesn't let the gate pass; None when it does."""
    if not text.strip():
        return "is empty"
    ev = block(text)
    if not ev:
        return "doesn't start with a gate-evidence block"
    if ev.get("gate") != gate:
        return f"is evidence for {ev.get('gate')!r}, not for this gate"
    results = {"result": ev.get("result")} | {k: v for k, v in ev.items() if k.startswith("check ")}
    results |= {f"check {c}": ev.get(f"check {c}") for c in CHECKS.get(gate, ())}
    for name, value in results.items():
        if value != "pass":
            return f"says {name}: {value or 'nothing'}"
    said = NOT_PASSED.search(HISTORY.split(text)[0])
    if said:
        return f"has a line that says {said[1]!r}"
    commit, files = ev.get("commit", ""), SPEAKS_FOR[gate]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        return "names no full commit"
    now = kit.files_id(files)
    if ev.get("files_sha256") != now or (kit.has(commit) and kit.files_id(files, commit) != now):
        return f"was made on another kit ({commit[:9]}), not on the one being released"
    return date_problem(ev.get("date"), kit, files, commit)


def lens_problem(text: str, kit: Kit) -> str | None:
    """The TradingView compile counts only for the file the kit ships."""
    try:
        ev = json.loads(text)
        file, sha, commit = ev.get("file", LENS_FILE), ev.get("file_sha256"), str(ev.get("kit_sha", ""))
        shipped = hashlib.sha256((kit.root / file).read_bytes()).hexdigest()
    except (ValueError, AttributeError, TypeError, OSError):
        return "isn't readable evidence for a file of this kit"
    if sha != shipped:
        return f"speaks for another {file} (sha256 {str(sha)[:12]}, the kit ships {shipped[:12]})"
    if ev.get("result") != "compiled" or ev.get("errors") != 0 or ev.get("table_drawn") is not True:
        return f"says result: {ev.get('result')}, errors: {ev.get('errors')}, table drawn: {ev.get('table_drawn')}"
    if not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        return "names no kit commit"
    if kit.has(commit) and hashlib.sha256(kit.git("show", f"{commit}:{file}").encode()).hexdigest() != sha:
        return f"names commit {commit}, which holds another {file}"
    return date_problem(ev.get("checked_on"), kit, (file,), commit)


def ledger_problem(text: str, kit: Kit) -> str | None:
    """The public ledger's record is about the server, so it names the server's commit, not the kit's."""
    try:
        ev = json.loads(text)
        days = [(dt.date.fromisoformat(d["day"]), d["qualifies"]) for d in ev["window_days"]]
        qualified, server = ev["qualified"], str(ev["prod_sha"])
    except (ValueError, KeyError, TypeError):
        return "isn't a ledger record"
    if qualified is not True or not all(ok is True for _, ok in days):
        return "says the days don't qualify"
    if len(days) != LEDGER_DAYS or any(b[0] - a[0] != dt.timedelta(days=1) for a, b in zip(days, days[1:])):
        return f"doesn't hold {LEDGER_DAYS} days in a row"
    if not re.fullmatch(r"[0-9a-f]{40}", server):
        return "names no server commit"
    fetched = _date(ev.get("fetched_at"))
    if fetched is None or fetched > dt.date.today() or fetched <= days[-1][0]:
        return "was fetched before its last day was over, or names no valid date"
    if (dt.date.today() - days[-1][0]).days > LEDGER_AGE:
        return f"ends on {days[-1][0]}, more than {LEDGER_AGE} days ago"
    return None


def problems(evidence_dir: Path, kit: Kit) -> dict[str, str]:
    """{gate: why it fails} for the gates that have an evidence file of their own."""
    out = {}
    for gate, name in GATES.items():
        f = Path(evidence_dir) / name
        if not f.is_file():
            out[gate] = f"{name} is missing"
            continue
        text = f.read_text(encoding="utf-8")
        try:
            why = (lens_problem(text, kit) if gate == "lens_verified" else ledger_problem(text, kit) if gate == "ledger_7_days"
                   else markdown_problem(gate, text, kit))
        except LookupError as e:
            why = f"can't be checked: {e}"
        if why:
            out[gate] = f"{name} {why}"
    return out


def missing_gates(evidence_dir: Path, root: Path = ROOT) -> list[str]:
    return list(problems(evidence_dir, Kit(root)))


def readme_unpublished(root: Path = ROOT) -> list[str]:
    text = (root / "README.md").read_text(encoding="utf-8")
    return ["readme_says_unpublished"] if any(m in text for m in README_UNPUBLISHED) else []


def codex_evidence(evidence_dir: Path, root: Path = ROOT, kit: Kit | None = None) -> list[str]:
    """The README names a Codex version, and a run record on that version passed on the hooks and skills being released."""
    m = README_CODEX_VERSION.search((root / "README.md").read_text(encoding="utf-8"))
    if not m:
        return ["codex_evidence:readme_names_no_codex_version"]
    runs = [p.read_text(encoding="utf-8") for p in sorted(evidence_dir.glob("codex-*.md"))]
    runs = [r for r in runs if not SUPERSEDED.search(r)]
    if not runs:
        return ["codex_evidence:no_codex_file"]
    runs = [r for r in runs if re.search(rf"codex-cli {re.escape(m[1])}(?!\.?\d)", r)]
    if not runs:
        return [f"codex_evidence:no_run_on_codex_{m[1]}"]
    try:
        kit = kit or Kit(root)
        passed = any(markdown_problem("codex_evidence", r, kit) is None for r in runs)
    except LookupError:  # not a git repository, so nothing says which kit this is
        passed = False
    return [] if passed else ["codex_evidence:no_passing_run_on_this_kit"]


def versions_differ(root: Path = ROOT, tag: str | None = None) -> list[str]:
    """One version everywhere: the package, its `__version__`, the number the kit writes on cards and labs, the lock file, the
    three manifests, and the tag being released."""
    found = {"pyproject.toml": tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]}
    for f, name in (("quantwright/__init__.py", "__version__"), ("quantwright/lab/common.py", "KIT_VERSION")):
        m = re.search(rf'^{name} = "([^"]+)"', (root / f).read_text(encoding="utf-8"), re.M)
        found[f] = m[1] if m else None
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))["package"]
    found["uv.lock"] = next((p.get("version") for p in lock if p["name"] == "quantwright"), None)
    for f in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json", "release/core-only-plugin.json"):
        found[f] = json.loads((root / f).read_text(encoding="utf-8")).get("version")
    if tag:
        found["the tag"] = tag.removeprefix("v")
    return [] if len(set(found.values())) == 1 else ["versions_differ:" + ",".join(f"{k}={v}" for k, v in found.items())]


def template(gate: str, kit: Kit) -> str:
    lines = [f"gate: {gate}", f"commit: {kit.commit}", f"files_sha256: {kit.files_id(SPEAKS_FOR[gate])}",
             f"date: {dt.date.today()}", "result: pending", *(f"check {c}: pending" for c in CHECKS.get(gate, ()))]
    return "```gate-evidence\n" + "\n".join(lines) + "\n```"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("evidence", nargs="?", type=Path, default=ROOT / "release" / "evidence")
    ap.add_argument("--tag", help="the release tag; it must be v<the kit's version>")
    ap.add_argument("--block", choices=sorted(SPEAKS_FOR), help="print the block to start this gate's evidence with")
    a = ap.parse_args(argv)
    try:
        kit = Kit(ROOT)
    except LookupError as e:
        print(f"kit release refused; failing gates: {', '.join(GATES)}\n  this folder is not a git repository with a commit ({e})")
        return 1
    if a.block:
        print(template(a.block, kit))
        return 0
    print(f"kit {kit.kit_id()} at commit {kit.commit}")
    why = problems(a.evidence, kit)
    failing = list(why)
    if kit.shallow():
        failing.append("history")
        why["history"] = "this clone has no full history, so no evidence can be dated (checkout with fetch-depth: 0)"
    if kit.dirty():
        failing.append("uncommitted")
        why["uncommitted"] = "tracked files differ from the commit: " + ", ".join(kit.dirty()[:5])
    from check_xfails import check as untracked_xfails  # no expected failure ships untracked
    if untracked_xfails():
        failing.append("xfails_tracked")
    failing += readme_unpublished() + codex_evidence(a.evidence, kit=kit) + versions_differ(tag=a.tag)
    if failing:
        print("kit release refused; failing gates: " + ", ".join(failing))
        for gate, reason in why.items():
            print(f"  {gate}: {reason}")
        due = [s for s, gates in SCHEDULE.items() if set(gates) & set(failing)]
        if due:
            print("gate schedule: " + "; ".join(due))
        return 1
    print("every gate's evidence passed on this kit")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
