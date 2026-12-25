# SPDX-License-Identifier: MIT
"""The Codex login the model-call tests borrow. `borrowed(home)` copies the file QW_CODEX_AUTH_FILE names into a temporary
CODEX_HOME and removes the copy at the end, also when the test fails.

Codex may renew a login while it runs. The renewed one is then only in the copy, and the original no longer works. So a changed
copy is written back to the file it came from, but only when QW_CODEX_AUTH_DEDICATED=1 says that file is kept for tests, and never
to the everyday login in ~/.codex. No value is ever printed."""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
import warnings
from pathlib import Path


def _write_whole(target: Path, data: bytes) -> None:
    """Mode 600, beside the target, then put in its place in one step."""
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", dir=target.parent)  # mkstemp makes it 600
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _is_everyday(source: Path) -> bool:
    everyday = Path.home() / ".codex" / "auth.json"
    return source == everyday.resolve() or (everyday.exists() and source.samefile(everyday))


def _is_login(data: bytes) -> bool:
    try:
        return bool(isinstance(v := json.loads(data), dict) and v)
    except ValueError:
        return False


def _give_back(source: Path, before: bytes, copy: Path) -> None:
    if os.environ.get("QW_CODEX_AUTH_DEDICATED") != "1" or not copy.is_file():
        return
    after = copy.read_bytes()
    if after == before:
        return
    if not source.is_file():
        why = "the file it came from is gone"
    elif _is_everyday(source):
        why = "it is the everyday login"
    elif source.read_bytes() != before:
        why = "the file it came from changed too"
    elif not _is_login(after):
        why = "the copy isn't whole"
    else:
        _write_whole(source, after)
        return
    warnings.warn(f"the Codex login changed during the test and was not written back: {why}", stacklevel=2)


@contextlib.contextmanager
def borrowed(home: Path):
    named = os.environ.get("QW_CODEX_AUTH_FILE")
    if not named or not Path(named).is_file():
        yield
        return
    source, copy = Path(named).resolve(), home / "auth.json"
    before = source.read_bytes()
    try:
        _write_whole(copy, before)
        yield
    finally:
        try:
            _give_back(source, before, copy)
        except OSError as e:
            warnings.warn(f"the Codex login could not be written back: {type(e).__name__}", stacklevel=2)
        finally:
            copy.unlink(missing_ok=True)
