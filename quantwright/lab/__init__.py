# SPDX-License-Identifier: MIT
"""The lab core: the hook-written event log, its chain check and count line, the TradingView guard
install, the hooks' handlers and the lockbox status reader.

Standard library only, so the hooks start fast and run before `qwk`'s own dependencies are installed.
Local counts are self-reported: an agent can skip them. Only the server's count is one others can rely on.
"""
