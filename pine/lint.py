# SPDX-License-Identifier: MIT
"""`qwk lint`: look-ahead and leak lints for Pine and Python, from the shared rules file.

    python pine/lint.py FILE [--rules PATH]      exit 0 nothing found, 1 found something, 2 not checked

FILE is .pine or .py (look-ahead, and in Python statistics written by hand) or .md or .html (overclaim words in a
report). The kit's own rules are in pine/lint-rules-kit.json (same schema, plus `group`); --rules replaces the app's file
only.

The rules are data. pine/lint-rules.json is generated from the app's lint-rules.json (the source) by the app's
scripts/syncLintRules.mjs; pine/lint-rules.SOURCE holds its SHA-256. Never edit it here. The schema:

  {"version": 1, "rules": [{
     "id": "PINE-LA-001",            unique
     "catches": "<what it finds>", "limits": "<what it does not check>"?     documentation, not read by the lint
     "language": "pine" | "python",
     "kind": "regex" | "call" | "never_true" | "same_bar",
        regex:      `pattern` is searched on each line (comments removed)
        call:       `pattern` names a function; each call's text plus the rest of its line is the context
        never_true: `pattern` is an impossible comparison on a line; the message names entry/exit from the if-block
        same_bar:   Python only: a trade priced before the close its condition knows (pine/samebar.py); `pattern` is empty
     "pattern": "<Python/JS-compatible regex>",
     "require": "<regex>"?,           call only: flag only when the context matches it
     "unless": "<regex>"?,            the finding is cleared when the line (regex) or context (call) matches it
     "message": "<text shown>",       never_true: "{kind}" is replaced by entry, exit or a
     "must_catch": "<code>",          a planted fixture the rule must flag
     "must_pass": "<code>"            a fixture it must not flag
  }]}

No data from banned third-party Pine tooling, no --tv. The language server (pine/lsp) reads these same rules. Output never says "clean" or "no look-ahead".
"""
from __future__ import annotations

import ast
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RULES_FILE = HERE / "lint-rules.json"
KIT_RULES_FILE = HERE / "lint-rules-kit.json"  # the kit's own rules; same schema + group
SUFFIXES = {".pine": "pine", ".py": "python", ".md": "text", ".html": "text"}
NOT_CHECKED_TEXT = ("Not checked: claims made in other words, and the figures (qwk artifact check compares a report's "
                    "figures with its card).")
NOT_CHECKED_ALWAYS = ("Not checked: look-ahead inside imported libraries, conditions on your data (the Lens counts "
                      "those), and patterns not in this list.")


def default_rules_path() -> Path:
    return RULES_FILE


def strip_comments(src: str, language: str) -> list[str]:
    mark = "//" if language == "pine" else "#"
    out = []
    for line in src.replace("\r\n", "\n").split("\n"):
        res, quote, i = [], None, 0
        while i < len(line):
            ch = line[i]
            if quote:
                if ch == "\\" and i + 1 < len(line):
                    res.append(line[i:i + 2])
                    i += 2
                    continue
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif line.startswith(mark, i):
                break
            res.append(ch)
            i += 1
        out.append("".join(res))
    return out


def _call_end(code: str, open_idx: int) -> int:
    depth, quote = 0, None
    for i in range(open_idx, len(code)):
        ch = code[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
    return len(code) - 1


def _block_kind(lines: list[str], i: int) -> str:
    if not re.match(r"\s*if\b", lines[i]):
        return "a"
    ind = len(lines[i]) - len(lines[i].lstrip())
    body = []
    for nxt in lines[i + 1:]:
        if nxt.strip() == "":
            continue
        if len(nxt) - len(nxt.lstrip()) <= ind:
            break
        body.append(nxt)
    text = "\n".join(body)
    if "strategy.entry(" in text or "strategy.order(" in text:
        return "entry"
    if any(c in text for c in ("strategy.close(", "strategy.exit(", "strategy.close_all(")):
        return "exit"
    return "a"


def _same_bar(src: str) -> list[int]:
    spec = importlib.util.spec_from_file_location("qw_pine_samebar", HERE / "samebar.py")
    found = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = found  # its dataclass looks its own module up
    spec.loader.exec_module(found)
    return found.find(ast.parse(src))


def lint_text(src: str, language: str, rules: list[dict]) -> dict:
    """{status: checked|not_checked, reason, findings: [{id, line, message}], checked: n, groups: {group: n}}"""
    rules = [r for r in rules if r["language"] == language]
    groups: dict[str, int] = {}
    for r in rules:
        groups[r.get("group", "look-ahead")] = groups.get(r.get("group", "look-ahead"), 0) + 1
    if language == "text":
        pass
    elif language == "pine":
        if not re.search(r"^[ \t]*//[ \t]*@version[ \t]*=[ \t]*[56]\b", src, re.M):
            return {"status": "not_checked", "reason": "no //@version=5 or 6 line, so this isn't read as Pine v5 or v6.",
                    "findings": [], "checked": len(rules)}
    else:
        try:
            ast.parse(src)
        except SyntaxError as e:
            return {"status": "not_checked", "reason": f"Python syntax error on line {e.lineno}.", "findings": [],
                    "checked": len(rules)}
    lines = src.replace("\r\n", "\n").split("\n") if language == "text" else strip_comments(src, language)
    code = "\n".join(lines)
    starts = [0]
    for ln in lines:
        starts.append(starts[-1] + len(ln) + 1)
    line_of = lambda pos: next(i for i in range(len(lines)) if starts[i + 1] > pos) + 1  # noqa: E731
    findings = []
    for r in rules:
        pat = re.compile(r["pattern"])
        unless = re.compile(r["unless"]) if r.get("unless") else None
        if r["kind"] in ("regex", "never_true"):
            for i, ln in enumerate(lines):
                if pat.search(ln) and not (unless and unless.search(ln)):
                    msg = r["message"].replace("{kind}", _block_kind(lines, i)) if r["kind"] == "never_true" else r["message"]
                    findings.append({"id": r["id"], "line": i + 1, "message": msg, "group": r.get("group", "look-ahead")})
        elif r["kind"] == "call":
            req = re.compile(r["require"]) if r.get("require") else None
            for m in pat.finditer(code):
                op = code.find("(", m.start())
                end = _call_end(code, op)
                eol = code.find("\n", end)
                ctx = code[m.start(): eol if eol >= 0 else len(code)]
                if req and not req.search(ctx):
                    continue
                if unless and unless.search(ctx):
                    continue
                findings.append({"id": r["id"], "line": line_of(m.start()), "message": r["message"],
                                 "group": r.get("group", "look-ahead")})
        elif r["kind"] == "same_bar":
            findings += [{"id": r["id"], "line": n, "message": r["message"], "group": r.get("group", "look-ahead")} for n in _same_bar(src)]
        else:
            raise ValueError(f"unknown rule kind {r['kind']}")
    findings.sort(key=lambda f: (f["line"], f["id"]))
    return {"status": "checked", "reason": None, "findings": findings, "checked": len(rules), "groups": groups,
            "language": language}


def load_rules(path: Path, kit: Path | None = None) -> list[dict]:
    """The rules of `path` (the app's file), plus the kit's own file when `kit` names it (main() always passes it)."""
    rules = json.loads(path.read_text(encoding="utf-8"))["rules"]
    if kit is not None and kit.exists():
        rules = rules + json.loads(kit.read_text(encoding="utf-8"))["rules"]
    return rules


GROUP_WORDS = {"look-ahead": "known look-ahead patterns", "definitions": "statistics written by hand",
               "overclaim": "overclaim words and phrases"}


def report(res: dict) -> tuple[int, str]:
    if res["status"] == "not_checked":
        return 2, f"Not checked: {res['reason']}"
    out = [f"{f['id']} line {f['line']}: {f['message']}" for f in res["findings"]]
    groups = res.get("groups") or {"look-ahead": res["checked"]}
    for g, n in groups.items():
        k = sum(1 for f in res["findings"] if f.get("group", "look-ahead") == g)
        out.append(f"We checked {n} {GROUP_WORDS.get(g, g)}: " + (f"found {k}" if k else "found none of them"))
    out.append(NOT_CHECKED_TEXT if res.get("language") == "text" else NOT_CHECKED_ALWAYS)
    return (1 if res["findings"] else 0), "\n".join(out)


def main(argv: list[str]) -> int:
    args = list(argv)
    rules_path = default_rules_path()
    if "--rules" in args:
        i = args.index("--rules")
        rules_path = Path(args[i + 1])
        del args[i:i + 2]
    if len(args) != 1:
        print("Not checked: give one .pine or .py file.")
        return 2
    path = Path(args[0])
    lang = SUFFIXES.get(path.suffix)
    if lang is None:
        print("Not checked: only .pine, .py, .md and .html files are read.")
        return 2
    if not rules_path.exists():
        print(f"Not checked: the rules file is missing ({rules_path}).")
        return 2
    try:
        src = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"Not checked: the file can't be read ({e.__class__.__name__}).")
        return 2
    code, text = report(lint_text(src, lang, load_rules(rules_path, KIT_RULES_FILE)))
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
