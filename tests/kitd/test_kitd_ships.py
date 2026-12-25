# SPDX-License-Identifier: MIT
"""Duplicate keys in a qw.rule/1, what the plugin bundle and the wheel ship, and the kit's own
banned-forecast-phrase scan. Fixtures only; nothing here reaches a network."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from quantwright import cli, typedcode
from quantwright.util import Refused, loads_refusing_duplicates

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packaging"))
import build_bundle  # noqa: E402
from helpers import no_wheel_builder  # noqa: E402

DEFS = json.loads((ROOT / "vectors" / "qw-rule-1" / "definitions.json").read_text(encoding="utf-8"))
GOOD = DEFS["valid"][0]["def"]
TWO_VALUES = "Your rule gives `{}` two values. Nothing was run or counted."


def run(argv, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err)), out.getvalue(), err.getvalue()


# ---- a repeated key in a qw.rule/1 is refused, as the app's builder route does ----
def _with_duplicate(d: dict, key: str) -> str:
    """The definition's JSON text with `key` written twice (the second value differs), as json.dumps cannot."""
    text = json.dumps(d)
    first = f'"{key}": {json.dumps(d[key])}'
    assert first in text
    other = json.dumps("other") if not isinstance(d[key], str) else json.dumps(d[key] + "x")
    return text.replace(first, f'{first}, "{key}": {other}', 1)


def test_the_reader_refuses_a_repeated_key_with_the_apps_words():
    with pytest.raises(Refused) as e:
        loads_refusing_duplicates('{"a": 1, "b": {"c": 1, "c": 2}}')
    assert str(e.value) == TWO_VALUES.format("c")
    assert loads_refusing_duplicates('{"a": 1, "b": {"c": 1}}') == {"a": 1, "b": {"c": 1}}


@pytest.mark.parametrize("cmd", ["check", "code"])
def test_typed_rule_check_and_code_refuse_a_repeated_key(tmp_path, cmd):
    f = tmp_path / "rule.json"
    f.write_text(_with_duplicate(GOOD, "schema"), encoding="utf-8")
    code, out, err = run(["typed-rule", cmd, str(f)])
    assert code == 2 and TWO_VALUES.format("schema") in err
    f.write_text(json.dumps(GOOD), encoding="utf-8")
    assert run(["typed-rule", cmd, str(f)])[0] == 0  # the same rule without the repeat goes through


def test_typed_rule_read_refuses_a_kit_file_whose_definition_repeats_a_key(tmp_path):
    kit = typedcode.kit_code(GOOD)
    lines = kit.split("\n", 2)
    key = "schema"
    lines[1] = lines[1].replace(f'"{key}":', f'"{key}": "qw.rule/1", "{key}":', 1)
    f = tmp_path / "rule.py"
    f.write_text("\n".join(lines), encoding="utf-8")
    code, _, err = run(["typed-rule", "read", str(f)])
    assert code == 2 and TWO_VALUES.format(key) in err


# ---- what ships carries no internal file ----
BRIEF = r"(^|/)([^/]*[-_])?briefs?([-_.][^/]*)?(/|$)"  # a brief, not "debrief"


def _plugin_bundle_names():
    return [p.relative_to(ROOT).as_posix() for p in build_bundle.bundle_files(ROOT)]


def _bundle_problems(names, free_paths):
    return [n for n in names if not build_bundle.allowed(n, free_paths)
            or re.search(BRIEF + r"|(^|/)(K\d+[a-z]?-SCOPE\.md|setup\.py|\.gitignore)$", n)]


def test_the_plugin_bundle_holds_only_listed_user_files():
    free = json.loads((ROOT / "release" / "free-manifest.json").read_text(encoding="utf-8"))["free_paths"]
    names = _plugin_bundle_names()
    assert names and ".claude-plugin/plugin.json" in names
    assert _bundle_problems(names, free) == []
    assert not any(n.startswith("K") and n.endswith("-SCOPE.md") for n in names)


def test_must_fail_an_internal_file_in_the_bundle_list():
    free = json.loads((ROOT / "release" / "free-manifest.json").read_text(encoding="utf-8"))["free_paths"]
    names = _plugin_bundle_names() + ["K9-SCOPE.md", "setup.py", "skills/x/team-brief.md", "notes/x.md"]
    assert set(_bundle_problems(names, free)) == {"K9-SCOPE.md", "setup.py", "skills/x/team-brief.md", "notes/x.md"}


def _setuptools_python():
    for exe in (sys.executable, shutil.which("python3"), "/opt/homebrew/bin/python3", "/usr/bin/python3"):
        if exe and Path(exe).exists() and subprocess.run([exe, "-c", "import setuptools.build_meta"],
                                                         capture_output=True).returncode == 0:
            return exe
    return None


KIT_FOLDERS = ("templates", "learn", "pine", "vectors", "futures")  # futures/ ships for session-align
WHEEL_ALLOWED = re.compile(r"^(quantwright/(?!_kit/)[^/]+(/[^/]+)*|quantwright/_kit/(" + "|".join(KIT_FOLDERS) + r")/.+|"
                           r"quantwright-[^/]+\.dist-info/.+)$")
WHEEL_INTERNAL = re.compile(BRIEF + r"|(^|/)(K\d+[a-z]?-SCOPE\.md|setup\.py|.*/tests?/.*|__pycache__/.*|\.DS_Store)$")


def wheel_problems(names):
    return [n for n in names if not WHEEL_ALLOWED.match(n) or WHEEL_INTERNAL.search(n)]


def _build_wheel(tmp: Path, plant: str | None = None) -> list[str]:
    exe = _setuptools_python()
    if exe is None:
        no_wheel_builder()
    src = tmp / "src"
    src.mkdir()
    for name in ("pyproject.toml", "setup.py", "README.md", "LICENSE"):
        shutil.copy(ROOT / name, src / name)
    ign = shutil.ignore_patterns("__pycache__", "*.pyc")
    for d in ("quantwright", *KIT_FOLDERS):
        shutil.copytree(ROOT / d, src / d, ignore=ign)
    if plant:
        (src / plant).parent.mkdir(parents=True, exist_ok=True)
        (src / plant).write_text("internal\n", encoding="utf-8")
    out = tmp / "out"
    out.mkdir()
    r = subprocess.run([exe, "-c", "import setuptools.build_meta as b, sys; print(b.build_wheel(sys.argv[1]))", str(out)],
                       cwd=src, env={**os.environ, "PIP_NO_INDEX": "1"}, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    return zipfile.ZipFile(next(out.glob("quantwright-*.whl"))).namelist()


def test_the_wheel_holds_only_the_package_and_the_four_kit_folders(tmp_path):
    names = _build_wheel(tmp_path)
    assert any(n.startswith("quantwright/_kit/templates/") for n in names)
    assert wheel_problems(names) == []


def test_must_fail_an_internal_file_in_the_wheel(tmp_path):
    names = _build_wheel(tmp_path, plant="templates/K9-SCOPE.md")
    assert wheel_problems(names) == ["quantwright/_kit/templates/K9-SCOPE.md"]


# ---- the kit's own banned-forecast scan ----
# Copied from the app's BANNED_FORECAST_PHRASES (lib/api/words.ts). When
# the app's list changes, copy it here again. Python's \b and re.I work as in JS.
BANNED_FORECAST_PHRASES = [
    (r"pass probabilit(?:y|ies)", re.I),
    (r"chances? of (?:you |it |them |the \w+ )?pass(?:ing)?\b", re.I),
    (r"odds of (?:you |it |them |the \w+ )?pass(?:ing)?\b", re.I),
    (r"\byour chances\b", re.I),
    (r"\b(?:will|would) you pass\b", re.I),
    (r"\b(?:helps?|helped|helping) you pass\b", re.I),
    (r"probabilit(?:y|ies) of (?:you |it |them |the \w+ )?pass(?:ing)?\b", re.I),
    (r"\bpass_probabilit(?:y|ies)\b", 0),
    (r"\bpass_range_90\b", 0),
    (r"\bchance_[a-z_]+", 0),
    (r"\bcertificates?\b", re.I),
    (r"\buncontaminated\b", re.I),
]
BANNED_RX = [re.compile(p, f) for p, f in BANNED_FORECAST_PHRASES]
TEXT_SUFFIXES = {".py", ".md", ".toml", ".json", ".html", ".txt", ".yaml", ".yml", ".pine"}
SKIP_PARTS = {"tests", ".git", "__pycache__", ".venv", "release", "packaging", "dist"}  # tests plant the phrases on purpose


def banned_hits(text: str) -> list[str]:
    return [m.group(0) for rx in BANNED_RX for m in rx.finditer(text)]


def kit_text_files(root: Path):
    free = json.loads((root / "release" / "free-manifest.json").read_text(encoding="utf-8"))["free_paths"]
    for rel in free:
        base = root / rel
        for p in ([base] if base.is_file() else sorted(base.rglob("*")) if base.is_dir() else []):
            if p.is_file() and p.suffix in TEXT_SUFFIXES and not SKIP_PARTS & set(p.relative_to(root).parts):
                yield p


def test_no_banned_forecast_phrase_in_the_kits_user_facing_text():
    found = [f"{p.relative_to(ROOT)}:{n} {h!r}" for p in kit_text_files(ROOT)
             for n, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1)
             for h in banned_hits(line)]
    assert found == []


def test_the_scan_covers_the_text_that_held_the_phrase():
    names = {p.relative_to(ROOT).as_posix() for p in kit_text_files(ROOT)}
    assert {"quantwright/tvread.py", "pitfalls/sizing-and-kelly.md", "skills/prop-rules-sim/evals/cases.json",
            "README.md", "templates/lab/LAB.md"} <= names


@pytest.mark.parametrize("text", ["Pass probability 60%", "your chances are good", "odds of passing", "a certificate",
                                  "pass_probability", "chance_to_pass", "Will you pass?", "uncontaminated"])
def test_must_fail_each_banned_phrase_is_found(text):
    assert banned_hits(text)


def test_the_allowed_statistical_words_are_not_flagged():
    assert banned_hits("probability of backtest overfitting (PBO); this could be chance; deflated Sharpe") == []
