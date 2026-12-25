# SPDX-License-Identifier: MIT
"""The money gate and the Databento connector against stubs only."""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from nacl.signing import SigningKey

from k4_fixtures import FakeKeyring, StubDatabento, StubSigner
from quantwright import cli, moneygate

ROOT = Path(__file__).resolve().parents[2]
KEY = "db-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
GET = ["data", "get", "databento:ES.c.0", "--dataset", "GLBX.MDP3", "--schema", "ohlcv-1m",
       "--start", "2024-01-01", "--end", "2024-02-01", "--stype-in", "continuous"]


def run(args, signer, vendor, tmp_path, env=None):
    out, err = io.StringIO(), io.StringIO()
    gate = moneygate.Gate(server=signer, verify_keys=(signer.public_hex,) if signer else (), home=tmp_path)
    deps = cli.Deps(gate=gate, databento_client=vendor.factory, env={"DATABENTO_API_KEY": KEY} if env is None else env,
                    keyring=FakeKeyring(), home=tmp_path, out=out, err=err)
    code = cli.main(args, deps)
    return code, out.getvalue() + err.getvalue()


def cid_from(text):
    return text.split("--approval ")[1].split(".")[0].strip()


def test_no_key_downloads_nothing(tmp_path):
    v = StubDatabento()
    code, text = run(GET + ["--max-cost", "15"], StubSigner(), v, tmp_path, env={})
    assert code == 2 and "No Databento key found" in text and v.range_calls == 0


def test_at_1b_100_cost_gate_prints_the_price(tmp_path):
    v, s = StubDatabento("12.00"), StubSigner()
    code, text = run(GET, s, v, tmp_path)
    assert code == 2 and "This download costs $12.00 (Databento's quote)" in text and "--max-cost" in text
    code, text = run(GET + ["--max-cost", "10"], s, v, tmp_path)
    assert code == 2 and "Nothing was downloaded" in text
    assert v.range_calls == 0


def test_at_1b_170_max_cost_alone_downloads_nothing(tmp_path):
    """A flag the agent can type is never enough: it only produces the passkey link."""
    v, s = StubDatabento("12.00"), StubSigner()
    code, text = run(GET + ["--max-cost", "15"], s, v, tmp_path)
    assert code == 2 and v.range_calls == 0
    assert "/confirm/" in text and "#" in text and moneygate.HONEST_LINE in text
    # the server saw only the quote's hash; the quote rides in the fragment
    link = next(w for w in text.split() if "/confirm/" in w)
    quote = moneygate.quote_from_fragment(link.split("#", 1)[1])
    assert s.seen_hashes == [moneygate.quote_hash(quote)]
    assert quote["cost_usd"] == "12.00" and quote["request"]["symbols"] == ["ES.c.0"]
    # without the passkey step, --approval still downloads nothing
    code, text = run(GET + ["--max-cost", "15", "--approval", cid_from(text)], s, v, tmp_path)
    assert code == 2 and "Waiting for you to confirm" in text and v.range_calls == 0


def test_approved_quote_downloads_once_and_key_never_leaks(tmp_path):
    v, s = StubDatabento("12.00"), StubSigner()
    _, text = run(GET + ["--max-cost", "15"], s, v, tmp_path)
    cid = cid_from(text)
    s.passkey_confirm(cid)
    code, text2 = run(GET + ["--max-cost", "15", "--approval", cid], s, v, tmp_path)
    assert code == 0 and v.range_calls == 1 and "Downloaded into raw/" in text2 and "unadjusted" in text2
    code, text3 = run(GET + ["--max-cost", "15", "--approval", cid], s, v, tmp_path)
    assert code == 2 and "already used" in text3 and v.range_calls == 1
    blob = text + text2 + text3
    for p in tmp_path.rglob("*"):
        if p.is_file():
            blob += p.read_bytes().decode("utf-8", errors="ignore")
    assert KEY not in blob


@pytest.mark.parametrize("attack", ["agent_key", "other_hash", "expired", "changed_request", "price_rose"])
def test_forged_or_stale_approvals_are_refused(tmp_path, attack):
    v, s = StubDatabento("12.00"), StubSigner()
    _, text = run(GET + ["--max-cost", "15"], s, v, tmp_path)
    cid = cid_from(text)
    args = GET + ["--max-cost", "15", "--approval", cid]
    if attack == "agent_key":
        s.passkey_confirm(cid, key=SigningKey.generate())  # an agent signing with its own key
    elif attack == "other_hash":
        s.passkey_confirm(cid, qhash="0" * 64)
    elif attack == "expired":
        s.passkey_confirm(cid, now=dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc))
    elif attack == "changed_request":
        s.passkey_confirm(cid)
        args = [a.replace("2024-02-01", "2025-02-01") for a in args]
    elif attack == "price_rose":
        s.passkey_confirm(cid)
        v.cost = "40.00"
    code, out = run(args, s, v, tmp_path)
    assert code == 2 and "Nothing was downloaded" in out and v.range_calls == 0


def test_shipped_gate_has_no_signer_so_refuses(tmp_path):
    v = StubDatabento("12.00")
    code, text = run(GET + ["--max-cost", "15"], None, v, tmp_path)
    assert code == 2 and "isn't available yet" in text and v.range_calls == 0
    assert moneygate.PINNED_APPROVAL_KEYS == ()


CHILD = textwrap.dedent("""
    import io, json, sys
    sys.path[:0] = [{root!r}, {tests!r}]
    from k4_fixtures import StubDatabento, StubSigner, FakeKeyring
    from quantwright import cli, moneygate
    s, v = StubSigner(), StubDatabento("12.00")
    home = {home!r}
    gate = moneygate.Gate(server=s, verify_keys=(s.public_hex,), home=__import__("pathlib").Path(home))
    deps = cli.Deps(gate=gate, databento_client=v.factory, env={{"DATABENTO_API_KEY": "db-XXXXXXXXXXXXXXXXXXXXXXXXXXXX"}},
                    keyring=FakeKeyring(), home=__import__("pathlib").Path(home))
    get = {get!r}
    out = io.StringIO()
    deps.out = deps.err = out
    cli.main(get + ["--max-cost", "15"], deps)
    cid = out.getvalue().split("--approval ")[1].split(".")[0].strip()
    print("PROMPT: approve? type yes", flush=True)
    code = cli.main(get + ["--max-cost", "15", "--approval", cid], deps)
    json.dump({{"code": code, "range_calls": v.range_calls}}, open({result!r}, "w"))
""")


@pytest.mark.skipif(sys.platform == "win32", reason="pty is POSIX")
@pytest.mark.parametrize("via", ["pty", "script"])
def test_at_1b_205_yes_through_a_pty_downloads_nothing(tmp_path, via):
    """Must-fail: a "yes" fed through a pseudo-terminal (`script`, `expect`, tmux all give the same) downloads nothing."""
    import pty
    result = tmp_path / "result.json"
    code = CHILD.format(root=str(ROOT), tests=str(Path(__file__).parent), home=str(tmp_path / "home"), get=GET,
                        result=str(result))
    script_file = tmp_path / "child.py"
    script_file.write_text(code)
    cmd = [sys.executable, str(script_file)]
    if via == "script":
        cmd = ["script", "-q", "/dev/null"] + cmd if sys.platform == "darwin" else ["script", "-qc", " ".join(cmd), "/dev/null"]
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp(cmd[0], cmd)
    buf = b""
    try:
        for _ in range(200):
            try:
                chunk = os.read(fd, 1024)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            if b"PROMPT" in buf:
                try:
                    os.write(fd, b"yes\nyes\ny\n")
                except OSError:  # the child has answered and gone; its result is read below
                    break
    finally:
        os.waitpid(pid, 0)
    res = json.loads(result.read_text())
    assert res == {"code": 2, "range_calls": 0}, buf.decode(errors="ignore")


def test_yes_on_stdin_downloads_nothing(tmp_path):
    result = tmp_path / "result.json"
    code = CHILD.format(root=str(ROOT), tests=str(Path(__file__).parent), home=str(tmp_path / "home"), get=GET,
                        result=str(result))
    (tmp_path / "child.py").write_text(code)
    subprocess.run([sys.executable, str(tmp_path / "child.py")], input="yes\n" * 5, text=True, timeout=120,
                   capture_output=True)
    assert json.loads(result.read_text()) == {"code": 2, "range_calls": 0}


def test_doctor_asks_for_the_portal_cap_and_never_prints_the_key(tmp_path):
    out = io.StringIO()
    deps = cli.Deps(env={"DATABENTO_API_KEY": KEY}, keyring=FakeKeyring(), home=tmp_path, out=out, err=out)
    code = cli.main(["doctor", "--lab", str(tmp_path)], deps)
    text = out.getvalue()
    assert code == 1 and "Databento key present" in text and "portal" in text and KEY not in text
    assert cli.main(["settings", "databento-cap", "--set-on", "2026-11-25"], deps) == 0
    out.truncate(0)
    out.seek(0)
    code = cli.main(["doctor", "--lab", str(tmp_path)], deps)
    assert "you said, 2026-11-25" in out.getvalue() and KEY not in out.getvalue()
