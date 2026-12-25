# SPDX-License-Identifier: MIT
"""The decision trainer, `qwk learn decide`, with commit-then-reveal. The scenarios hold no answer;
the reveal hook and the server guard apply to DEC- ids as to SIM- ones. No network: the sender is a stub."""
from __future__ import annotations

import copy
import io
import json
import sys

import pytest

from quantwright.lab import cli as lab_cli
from quantwright.lab import hooks, learn

from k2_fixtures import ROOT, env_for

sys.path.insert(0, str(ROOT / "learn" / "tools"))
import build_decide  # noqa: E402

NOW = hooks.utcnow()
IDS = ["DEC-FAIL", "DEC-HOLDOUT", "DEC-TRIES"]


class Server:
    def __init__(self):
        self.calls, self.commits = [], {}

    def __call__(self, url, body):
        self.calls.append((url, body))
        if url.endswith("/commit"):
            self.commits[(body["case"], body["token"])] = True
            return 201, {"ok": True}
        if (body["case"], body["token"]) not in self.commits:
            return 409, {"error": "commit first"}
        return 200, {"case": body["case"], "answer": "stub key"}


@pytest.fixture
def env(tmp_path):
    return env_for(tmp_path)


def bash(cmd):
    return json.dumps({"session_id": "s1", "cwd": "/tmp", "tool_name": "Bash", "tool_input": {"command": cmd}})


def test_the_exercises_are_listed_and_shown_with_their_options():
    code, text = learn.decide()
    assert code == 0 and all(i in text for i in IDS)
    code, text = learn.decide("DEC-TRIES")
    assert code == 0 and "A." in text and "B." in text and "C." in text
    assert "qwk learn commit DEC-TRIES <letter>" in text
    assert learn.decide("DEC-NOPE") == (1, "There's no decision exercise called DEC-NOPE. Nothing was shown.")


def test_no_answer_is_in_the_kit():
    doc = json.loads((ROOT / "learn" / "decide" / "decisions.json").read_text())
    assert sorted(learn.decisions()) == IDS
    for d in doc["decisions"]:
        assert set(d) == {"id", "title", "scenario", "question", "options"}, d["id"]
        for o in d["options"].values():
            assert set(o) == {"text", "does"}  # facts about the option, never a verdict or a key
    assert not any(w in json.dumps(doc).lower() for w in ("best_option", "correct", "right answer", "answer\""))


def test_reveal_before_commit_gets_a_note_and_sends_nothing(env):
    srv = Server()
    out = hooks.run("learn-reveal", bash("qwk learn reveal DEC-HOLDOUT"), env, NOW)[1]
    assert json.loads(out)["hookSpecificOutput"] == {"hookEventName": "PreToolUse", "additionalContext": learn.NO_GUESS.format(id="DEC-HOLDOUT")}
    assert learn.reveal("DEC-HOLDOUT", env, post=srv) == (1, learn.REVEAL_FIRST)
    assert srv.calls == []


def test_commit_a_letter_then_reveal(env):
    srv = Server()
    assert learn.commit("DEC-HOLDOUT", "b", "70", env, post=srv)[0] == 0
    assert learn.has_commit("DEC-HOLDOUT", env)
    assert hooks.run("learn-reveal", bash("qwk learn reveal DEC-HOLDOUT"), env, NOW) == (0, "", "")
    code, text = learn.reveal("DEC-HOLDOUT", env, post=srv)
    assert code == 0 and "stub key" in text and "Your guess: B" in text
    assert srv.calls[0][1]["guess"] == "B"
    assert [u.rsplit("/", 1)[1] for u, _ in srv.calls] == ["commit", "reveal"]


def test_a_guess_that_is_not_a_letter_is_refused_and_nothing_is_saved(env):
    srv = Server()
    code, text = learn.commit("DEC-TRIES", "Z", "50", env, post=srv)
    assert (code, text) == (1, "Pick one of the letters: A, B, C. Nothing was saved.")
    assert not learn.has_commit("DEC-TRIES", env) and srv.calls == []


def test_the_cli_runs_decide():
    out, err = io.StringIO(), io.StringIO()
    assert lab_cli.main(["learn", "decide", "DEC-FAIL"], out=out, err=err) == 0
    assert "DEC-FAIL" in out.getvalue()
    assert lab_cli.main(["learn", "decide", "DEC-NOPE"], out=io.StringIO(), err=err) == 1


# ---------- the keys are generated, from the definitions, and never inside the kit (LAB's pattern) ----------

def test_each_decision_has_exactly_one_sound_option_and_the_key_names_it():
    keys = build_decide.build_keys()
    assert sorted(keys) == IDS
    assert {k: v["best_option"] for k, v in keys.items()} == {"DEC-FAIL": "A", "DEC-HOLDOUT": "B", "DEC-TRIES": "C"}
    for k in keys.values():
        assert k["answer"].startswith(k["best_option"] + " is the sound choice")


def test_a_decision_with_two_sound_options_or_none_is_refused():
    d = copy.deepcopy(build_decide.definitions()[0])
    twin = copy.deepcopy(d)
    for o in twin["options"].values():  # make every option sound
        o["does"] = {f: build_decide.RULES[f][0] for f in o["does"]}
    with pytest.raises(SystemExit, match="3 sound options"):
        build_decide.build_key(twin)
    for o in d["options"].values():  # make every option break its rules
        o["does"] = {f: not build_decide.RULES[f][0] for f in o["does"]}
    with pytest.raises(SystemExit, match="0 sound options"):
        build_decide.build_key(d)


def test_the_keys_file_is_refused_inside_the_kit(tmp_path):
    with pytest.raises(SystemExit, match="never go inside the kit"):
        build_decide.write_keys(ROOT / "learn" / "decide" / "keys.json")


def test_no_decision_answer_text_is_in_the_kit():
    answers = [k["answer"] for k in build_decide.build_keys().values()]
    for f in ROOT.rglob("*"):
        if f.is_file() and f.suffix in {".md", ".json", ".py"} and ".git" not in f.parts and "__pycache__" not in f.parts:
            t = f.read_text(encoding="utf-8", errors="ignore")
            assert not any(a in t for a in answers), f
