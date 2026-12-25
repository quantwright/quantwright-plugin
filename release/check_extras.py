# SPDX-License-Identifier: MIT
"""The boundary check for the subscriber extras pack (kit side).

The extras live in a separate private repository. This module holds the rules that repository's manifest and file list
must meet, so the same check runs there and in this kit's tests, on plain data:
  - the manifest excludes everything the free manifest says never goes in the pack (TradingView, Tiingo, mode 2);
  - the manifest's header helper is `qwk pack-header` (the free kit's name for it);
  - no trust or legal file is in the pack (the licence and trust files stay in the free kit);
  - no file is one the free list names as a file (the free kit already ships it) and none is TradingView or mode-2 content.

    errors(manifest, files, free_manifest, texts=None) -> list[str]     files: the pack's relative paths
"""
from __future__ import annotations

import re

HELPER = "qwk pack-header"
TRUST_OR_LEGAL = re.compile(r"(^|/)(SECURITY|TRADEMARKS|THIRD-PARTY-NOTICES|DATA-NOTICE|LICENSE|terms|privacy)[^/]*$|(^|/)(legal|trust)/", re.I)
FORBIDDEN_CONTENT = re.compile(r"tradingview|tiingo|mode[- ]?2", re.I)


def _on_free_list(path: str, free_paths: list[str]) -> bool:
    """Only a file the free list names itself counts: the pack adds skills beside the free ones, under the same folders."""
    return path in free_paths


def errors(manifest: dict, files: list[str], free_manifest: dict, texts: dict[str, str] | None = None) -> list[str]:
    errs = []
    for need in free_manifest.get("never_in_the_closed_pack", []):
        if need not in manifest.get("exclusions", []):
            errs.append(f"the manifest does not exclude {need}")
    if manifest.get("source", {}).get("headersHelper") != HELPER:
        errs.append(f"the header helper must be `{HELPER}`")
    for f in files:
        if TRUST_OR_LEGAL.search(f):
            errs.append(f"{f}: a trust or legal file is not part of the pack")
        if _on_free_list(f, free_manifest.get("free_paths", [])):
            errs.append(f"{f}: already in the free kit")
        if FORBIDDEN_CONTENT.search(f):
            errs.append(f"{f}: TradingView or mode-2 content is never in the pack")
    for f, text in (texts or {}).items():
        if FORBIDDEN_CONTENT.search(text):
            errs.append(f"{f}: its text names TradingView or mode 2")
    return errs
