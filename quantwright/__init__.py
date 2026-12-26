# SPDX-License-Identifier: MIT
"""QuantWright kit: the `qwk` command.

The one counted primitive in the library is `record()`: it logs a version on your
machine. Local counts are self-reported; only the server's count is one others can rely on.
"""
__version__ = "0.1.3"

from .records import record  # noqa: E402,F401
