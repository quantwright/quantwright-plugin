# SPDX-License-Identifier: MIT
"""codex_login.borrowed, with made-up files only: a login Codex renews during a test goes back to the file it came from, when
that file is marked as kept for tests."""
from __future__ import annotations

import os
import sys
import warnings
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import codex_login  # noqa: E402

OLD, NEW = b'{"made_up": "old"}', b'{"made_up": "new"}'


@pytest.fixture
def login(tmp_path, monkeypatch):
    """(the file the login comes from, the temporary CODEX_HOME), with a home folder of its own."""
    kept, home = tmp_path / "kept", tmp_path / "codex-home"
    kept.mkdir(), home.mkdir(), (tmp_path / "me").mkdir()
    (kept / "auth.json").write_bytes(OLD)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "me"))
    monkeypatch.setenv("QW_CODEX_AUTH_FILE", str(kept / "auth.json"))
    monkeypatch.setenv("QW_CODEX_AUTH_DEDICATED", "1")
    return kept / "auth.json", home


def _borrow(home, change=NEW, before_end=lambda: None):
    with codex_login.borrowed(home):
        assert (home / "auth.json").read_bytes() == OLD
        if os.name == "posix":
            assert (home / "auth.json").stat().st_mode & 0o777 == 0o600
        if change is not None:
            (home / "auth.json").write_bytes(change)
        before_end()


def _only(source, holds):
    assert source.read_bytes() == holds and [p.name for p in source.parent.iterdir()] == ["auth.json"]


def test_a_renewed_login_goes_back_and_the_copy_is_removed(login):
    source, home = login
    source.chmod(0o644)
    _borrow(home)
    _only(source, NEW)
    assert list(home.iterdir()) == []
    if os.name == "posix":
        assert source.stat().st_mode & 0o777 == 0o600


def test_it_goes_back_when_the_test_fails_too(login):
    source, home = login

    def fails():
        raise AssertionError("the test failed")
    with pytest.raises(AssertionError, match="the test failed"):
        _borrow(home, before_end=fails)
    _only(source, NEW)
    assert list(home.iterdir()) == []


def test_an_unchanged_login_is_not_written(login):
    source, home = login
    was = source.stat()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        _borrow(home, change=None)
    now = source.stat()
    assert (now.st_ino, now.st_mtime_ns, now.st_mode) == (was.st_ino, was.st_mtime_ns, was.st_mode)
    assert list(home.iterdir()) == []


@pytest.mark.parametrize("mark", [None, "", "0", "yes"])
def test_a_file_not_marked_is_never_written(login, monkeypatch, mark):
    source, home = login
    monkeypatch.delenv("QW_CODEX_AUTH_DEDICATED")
    if mark is not None:
        monkeypatch.setenv("QW_CODEX_AUTH_DEDICATED", mark)
    _borrow(home)
    _only(source, OLD)
    assert list(home.iterdir()) == []


def test_a_file_that_is_gone_is_not_made_again(login):
    source, home = login
    with pytest.warns(UserWarning, match="is gone"):
        _borrow(home, before_end=source.unlink)
    assert list(source.parent.iterdir()) == [] and list(home.iterdir()) == []


def test_no_file_to_start_with_copies_nothing(login):
    source, home = login
    source.unlink()
    with codex_login.borrowed(home):
        assert list(home.iterdir()) == []
    assert list(source.parent.iterdir()) == []


@pytest.mark.parametrize("how", ["named", "through a link", "a second name"])
def test_the_everyday_login_is_never_written_even_when_marked(login, tmp_path, monkeypatch, how):
    source, home = login
    everyday = tmp_path / "me" / ".codex" / "auth.json"
    everyday.parent.mkdir()
    everyday.write_bytes(OLD)
    if how == "named":
        monkeypatch.setenv("QW_CODEX_AUTH_FILE", str(everyday))
    else:
        source.unlink()
        try:
            source.symlink_to(everyday) if how == "through a link" else os.link(everyday, source)
        except OSError:
            pytest.skip("this system makes no such link")
    with pytest.warns(UserWarning, match="everyday"):
        _borrow(home)
    assert everyday.read_bytes() == OLD and list(home.iterdir()) == []


def test_a_new_sign_in_during_the_test_is_kept(login):
    source, home = login
    with pytest.warns(UserWarning, match="changed too"):
        _borrow(home, before_end=lambda: source.write_bytes(b'{"made_up": "signed in again"}'))
    _only(source, b'{"made_up": "signed in again"}')


@pytest.mark.parametrize("half", [b"", b'{"made_up": "ne', b"{}"])
def test_half_a_file_does_not_replace_the_login(login, half):
    source, home = login
    with pytest.warns(UserWarning, match="whole"):
        _borrow(home, change=half)
    _only(source, OLD)


def test_a_write_that_fails_leaves_the_old_file_and_removes_the_copy(login, monkeypatch):
    source, home = login

    def full(*_):
        raise OSError("disk full")
    with pytest.warns(UserWarning, match="could not be written back"):
        _borrow(home, before_end=lambda: monkeypatch.setattr(codex_login.os, "replace", full))
    _only(source, OLD)
    assert list(home.iterdir()) == []


def test_both_model_call_files_borrow_the_login_and_neither_copies_it_itself():
    for name in ("test_codex.py", "test_codex_exec_e2e.py"):
        text = (HERE / name).read_text(encoding="utf-8")
        assert "codex_login.borrowed(" in text and "auth.json" not in text, name
