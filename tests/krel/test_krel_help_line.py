# SPDX-License-Identifier: MIT
"""A `qwk` that stops on an error it didn't expect says where to get help, and sends nothing itself."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HELP = "support@quantwright.com"


def python(code: str):
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=ROOT,
                          env={**os.environ, "PYTHONPATH": str(ROOT)})


CRASH = """
import sys
from quantwright import cli
def broken(argv, deps):
    raise {error}
cli._lint = broken
sys.argv = ["qwk", "lint"]
cli.main()
"""


def test_an_unexpected_error_keeps_its_traceback_and_names_the_address():
    r = python(CRASH.format(error="RuntimeError('made-up failure')"))
    assert r.returncode == 1 and r.stdout == ""
    assert "Traceback" in r.stderr and "RuntimeError: made-up failure" in r.stderr
    last = r.stderr.strip().splitlines()[-1]
    assert HELP in last and "Nothing was sent to us" in last


def test_stopping_it_yourself_is_not_a_failure():
    assert HELP not in python(CRASH.format(error="KeyboardInterrupt()")).stderr


def test_the_help_text_names_the_address():
    r = python("import sys; from quantwright import cli; sys.argv = ['qwk', '--help']; cli.main()")
    assert r.returncode == 0 and HELP in r.stdout


def test_a_caller_that_passes_its_own_arguments_keeps_its_own_hook():
    r = python("import sys, io\nfrom quantwright import cli\nbefore = sys.excepthook\n"
               "cli.main(['settings', 'debrief-count', 'status'], cli.Deps(out=io.StringIO(), err=io.StringIO()))\n"
               "assert sys.excepthook is before")
    assert r.returncode == 0, r.stderr
