# SPDX-License-Identifier: MIT
"""`qwk lab init --plan` and `qwk lab init --apply`: the file work of /quantwright:init in code.

--plan writes nothing. It lists, one line per file, what --apply would do, then what it found (a TradingView server
in the user's MCP config, Codex). --apply does it:
- copies `LAB.md` to `.quant/LAB.md` and the four `rules/` files to `.claude/rules/`;
- adds the marker blocks (`claude-block.md` to `CLAUDE.md`, `agents-block.md` to `AGENTS.md`, `gitignore-block.txt`
  to `.gitignore`); a block already present is left alone;
- never overwrites a file the user changed: a file that differs from both the kit's copy and the hash init recorded
  is left as it is, and the kit's copy is written beside it as `<name>.new`; a `<name>.new` that is already there
  and differs is never overwritten either: nothing is written for that file, and it says so;
- in `.gitignore`, adds the kit's lines missing from inside its own block (between the markers), so a line the kit
  adds later reaches labs made before it; nothing outside the block is touched;
- creates `research/` empty if it is absent, never deletes it;
- writes `.quant/lab.toml` from the template if it is absent (`qwk lab init-file`). Its `[files]` rows are init's own
  bookkeeping: for each kit file that is byte-equal to the kit's copy after the run (written, updated or already
  equal), init sets that file's row to its hash, adding the row if missing. A file kept as the user's keeps its row.
  No other row or line changes: line endings, comments, other rows and tables stay;
- if any write fails, puts back every file it changed in this run and says so.
Running --apply again with nothing changed changes nothing. The guard, the Codex hook and the training-off answer stay
their own commands (`qwk lab guard install`, `qwk lab codex-hook install`).
"""
from __future__ import annotations

import difflib
import hashlib
import re
import shutil
from pathlib import Path

from ..kitroot import KIT_ROOT
from .common import LAB_TOML, read_lab

TPL = KIT_ROOT / "templates" / "lab"
COPIES = [(".quant/LAB.md", "LAB.md")] + [(f".claude/rules/{n}", f"rules/{n}")
                                           for n in ("data.md", "pine.md", "research.md", "statements.md")]
BLOCKS = [("CLAUDE.md", "claude-block.md", "<!-- quantwright:begin -->"),
          ("AGENTS.md", "agents-block.md", "<!-- quantwright:begin -->"),
          (".gitignore", "gitignore-block.txt", "# quantwright:begin")]
GI_END = "# quantwright:end"
DIFF_LINES = 60
CODEX_STEPS = ("Its hooks, if you want them: after init, type qwk lab codex-hook install --server <name> (or "
               "--no-tradingview) in your own terminal, in this folder (Codex's sandbox can't write the project's "
               ".codex folder), then start Codex again here, type /hooks and trust the QuantWright entry.")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _recorded(lab: Path) -> dict:
    try:
        files = read_lab(lab).get("files") or {}
    except Exception:
        files = {}
    return {str(k): str(v) for k, v in files.items() if isinstance(v, str)}


def _missing_in_block(dest: Path) -> list[str]:
    """The kit's .gitignore lines missing from inside the user's QuantWright block; [] when there is no whole block."""
    lines = dest.read_text(encoding="utf-8", errors="replace").splitlines()
    try:
        a = lines.index(BLOCKS[2][2])
        b = lines.index(GI_END, a)
    except ValueError:
        return []
    have = {l.strip() for l in lines[a + 1:b]}
    kit = (TPL / "gitignore-block.txt").read_text(encoding="utf-8").splitlines()
    return [l for l in kit if l.strip() and l.strip() not in have and l not in (BLOCKS[2][2], GI_END)]


def _new_taken(dest: Path, want: bytes) -> bool:
    new = dest.with_name(dest.name + ".new")
    return new.exists() and new.read_bytes() != want


def plan(lab: Path) -> list[tuple[str, str, str]]:
    """(action, path, why) per file, in the order --apply works. Actions: write, update, unchanged, keep, keep-both,
    block, block-lines, has-block, mkdir."""
    lab = Path(lab).resolve()
    rec = _recorded(lab)
    out = []
    for rel, src in COPIES:
        want, dest = (TPL / src).read_bytes(), lab / rel
        if not dest.is_file():
            out.append(("write", rel, ""))
        elif dest.read_bytes() == want:
            out.append(("unchanged", rel, ""))
        elif rec.get(rel) == _sha(dest.read_bytes()):
            out.append(("update", rel, "the kit's copy changed; yours was not edited"))
        elif _new_taken(dest, want):
            out.append(("keep-both", rel, f"you edited it, and {Path(rel).name}.new is already there and differs: "
                                          "nothing is written for this file"))
        else:
            out.append(("keep", rel, f"you edited it; the kit's copy goes to {Path(rel).name}.new"))
    for rel, src, marker in BLOCKS:
        dest = lab / rel
        if not dest.is_file():  # absent (or not a file: --apply's write then fails, and it puts everything back)
            out.append(("write", rel, "with the QuantWright block"))
        elif marker in dest.read_text(encoding="utf-8", errors="replace"):
            miss = _missing_in_block(dest) if rel == ".gitignore" else []
            out.append(("block-lines", rel, "add inside the QuantWright block: " + ", ".join(miss)) if miss
                       else ("has-block", rel, "the block is already there"))
        else:
            out.append(("block", rel, "add the QuantWright block at the end"))
    out.append(("unchanged" if (lab / "research").is_dir() else "mkdir", "research/", ""))
    out.append(("unchanged" if (lab / LAB_TOML).is_file() else "write", LAB_TOML.as_posix(), ""))
    return out


WORDS = {"write": "write", "update": "update", "unchanged": "leave as it is", "keep": "keep yours",
         "keep-both": "leave alone", "block": "add a block to", "block-lines": "add lines to",
         "has-block": "leave as it is", "mkdir": "create (empty)"}


def plan_text(lab: Path, home: Path | None = None) -> str:
    from . import guard
    lab = Path(lab).resolve()
    lines = [f"{WORDS[a]} {p}" + (f" ({why})" if why else "") for a, p, why in plan(lab)]
    try:
        tv = guard.pick_server(guard.mcp_servers(lab, home), None)
        lines.append(f"TradingView server found: {tv}." if tv else "No TradingView MCP server found.")
    except guard.GuardError as e:
        lines.append(e.text.replace(" Nothing was written.", ""))
    lines.append(guard.READ_LIMIT_OFFER)
    codex = (lab / ".codex").is_dir() or shutil.which("codex") is not None
    lines.append(f"Codex: present. {CODEX_STEPS}" if codex else "Codex: not found.")
    lines.append("Nothing was written.")
    return "\n".join(lines)


def _block(dest: Path, src: str) -> bytes:
    block = (TPL / src).read_text(encoding="utf-8")
    if not dest.exists():
        return block.encode("utf-8")
    old = dest.read_text(encoding="utf-8")
    sep = "" if old.endswith("\n\n") or not old else ("\n" if old.endswith("\n") else "\n\n")
    return (old + sep + block).encode("utf-8")


ROW = re.compile(r'\s*(?:"(?P<dq>[^"]+)"|\'(?P<sq>[^\']+)\'|(?P<bare>[A-Za-z0-9_.\-/]+))\s*=\s*'  # any TOML key quoting
                 r'(?:"(?P<v>[^"]*)"|\'(?P<lv>[^\']*)\')')


def _set_rows(lab: Path, kit: dict) -> bytes:
    """lab.toml with the `[files]` row of each file in `kit` set to its hash there (only the quoted value changes),
    added if missing. Nothing else changes: other rows, comments and line endings stay."""
    raw = (lab / LAB_TOML).read_bytes()
    nl = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8")
    lines = text.splitlines()
    head = next((i for i, l in enumerate(lines) if re.match(r"\s*\[files\]", l)), None)
    end = len(lines) if head is None else next(
        (j for j in range(head + 1, len(lines)) if re.match(r"\s*\[", lines[j])), len(lines))
    have, last = set(), head
    for j in range(head + 1, end) if head is not None else ():
        m = ROW.match(lines[j])
        if m:
            key, v = m["dq"] or m["sq"] or m["bare"], "v" if m["v"] is not None else "lv"
            if key in kit:
                lines[j] = lines[j][:m.start(v)] + kit[key] + lines[j][m.end(v):]
            have.add(key)
            last = j
    add = [f'"{k}" = "{v}"' for k, v in sorted(kit.items()) if k not in have]
    if head is None:
        lines += ["[files]"] + add if add else []
    else:
        lines[last + 1:last + 1] = add
    if lines == text.splitlines():
        return raw
    return (nl.join(lines) + (nl if text.endswith(("\n", "\r")) or not text else "")).encode("utf-8")


def _block_lines(dest: Path, missing: list[str]) -> bytes:
    """`.gitignore` with `missing` added just above the block's end marker; nothing else changes."""
    lines = dest.read_bytes().decode("utf-8").splitlines(keepends=True)  # each line keeps its own ending
    a = next(i for i, l in enumerate(lines) if l.strip() == BLOCKS[2][2])
    b = next(i for i in range(a, len(lines)) if lines[i].strip() == GI_END)
    nl = lines[a][len(lines[a].rstrip("\r\n")):] or "\n"  # the begin marker's own line ending
    return "".join(lines[:b] + [m + nl for m in missing] + lines[b:]).encode("utf-8")


def _difference(mine: Path) -> str:
    """The user's file against the kit's copy beside it, to show as it is."""
    a, b = (p.read_text(encoding="utf-8", errors="replace").splitlines() for p in (mine, mine.with_name(mine.name + ".new")))
    lines = list(difflib.unified_diff(a, b, "yours", "the kit's", n=0, lineterm=""))
    more = f"\n(and {len(lines) - DIFF_LINES} more lines)" if len(lines) > DIFF_LINES else ""
    return f"The difference in {mine.name} (- only in yours, + only in the kit's):\n" + "\n".join(lines[:DIFF_LINES]) + more


def apply(lab: Path) -> tuple[int, str]:
    """Exit 0 done (or nothing to do), 2 a write failed and everything this run changed was put back."""
    from .guard import write_lab_file
    lab = Path(lab).resolve()
    steps = plan(lab)
    rows: dict[str, str] = {}  # kit file -> hash, for each one that is the kit's copy after this run
    before: dict[Path, bytes | None] = {}
    made_dirs: list[Path] = []
    done = {"wrote": [], "kept": [], "new": [], "blocks": [], "both": []}

    def put(path: Path, data: bytes) -> None:
        if path not in before:
            before[path] = path.read_bytes() if path.exists() else None
        for d in reversed([p for p in path.parents if not p.exists() and lab in (p, *p.parents)]):
            d.mkdir()
            made_dirs.append(d)
        path.write_bytes(data)

    current = None
    try:
        for action, rel, _ in steps:
            current = lab / rel
            if rel in [c[0] for c in COPIES]:
                want = (TPL / dict(COPIES)[rel]).read_bytes()
                if action in ("write", "update"):
                    put(current, want)
                    rows[rel] = _sha(want)
                    done["wrote"].append(rel)
                elif action == "keep":
                    new = current.with_name(current.name + ".new")
                    if not new.exists() or new.read_bytes() != want:
                        put(new, want)
                    done["kept"].append(rel)
                    done["new"].append(rel + ".new")
                elif action == "keep-both":
                    done["both"].append(rel)
                else:
                    rows[rel] = _sha(want)
            elif rel in [b[0] for b in BLOCKS]:
                if action in ("write", "block"):
                    put(current, _block(current, dict((b[0], b[1]) for b in BLOCKS)[rel]))
                    done["blocks"].append(rel)
                elif action == "block-lines":
                    put(current, _block_lines(current, _missing_in_block(current)))
                    done["blocks"].append(rel)
            elif rel == "research/" and action == "mkdir":
                current.mkdir()
                made_dirs.append(current)
                done["wrote"].append(rel)
        current = lab / LAB_TOML
        if not current.is_file():
            write_lab_file(lab)
            before.setdefault(current, None)
            done["wrote"].append(LAB_TOML.as_posix())
        new_toml = _set_rows(lab, rows)
        if current.read_bytes() != new_toml:
            put(current, new_toml)
            if LAB_TOML.as_posix() not in done["wrote"]:
                done["wrote"].append(LAB_TOML.as_posix())
    except (OSError, ValueError, StopIteration) as e:  # a write or a file it can't parse: put everything back
        for path, data in before.items():
            try:
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(data)
            except OSError:
                pass
        for d in reversed(made_dirs):
            try:
                d.rmdir()
            except OSError:
                pass
        if isinstance(e, UnicodeDecodeError):
            return 2, (f"Can't read {current} as UTF-8 (byte {e.start} is not UTF-8). Nothing was written (this run's "
                       "changes were put back). Save it as UTF-8 and run again.")
        why = getattr(e, "strerror", None) or str(e) or "it could not be read as text"
        return 2, f"Can't write to {current}: {why}. Nothing was written (this run's changes were put back)."
    out = []
    if done["wrote"]:
        out.append("Wrote: " + ", ".join(done["wrote"]) + ".")
    if done["blocks"]:
        out.append("Added the QuantWright block to: " + ", ".join(done["blocks"]) + ".")
    if done["kept"]:
        out.append("Kept your edited " + ", ".join(done["kept"]) + "; the kit's copy is beside it: "
                   + ", ".join(done["new"]) + ".")
        out += [_difference(lab / f) for f in done["kept"]]
    if done["both"]:
        out.append("Left alone: " + ", ".join(done["both"]) + " (yours) and " + ", ".join(f + ".new" for f in done["both"])
                   + " (already there, and not the kit's copy). Move the .new file away and run again for the kit's "
                   "copy.")
    return 0, "\n".join(out) if out else "Nothing changed: the lab is as init leaves it."
