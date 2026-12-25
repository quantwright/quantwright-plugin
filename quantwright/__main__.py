# SPDX-License-Identifier: MIT
"""`python -m quantwright` is the same as `qwk`."""
import sys

from .cli import main

sys.exit(main())
