# Licence check for the Pine language server

Recorded 2 December 2026, read 23 December 2026.

- The server is `qw_pine_lsp.py`, written here, MIT. It uses the Python standard library and `pine/lint.py`. It adds no package.
- Its rules are `pine/lint-rules.json`, our own (see `lint-rules.SOURCE`). No data from any banned third-party Pine tooling is used (the names are in `packaging/denied-dependencies.json`).
- It reads only the text the editor sends. It makes no network call and never touches TradingView.
- It says what `qwk lint` says and no more. It is not a Pine compiler and does not claim to match TradingView's.

Not checked here: the editor side. Claude Code starts the server from the plugin's `lspServers` entry; a client that does not read that field gets no diagnostics. The tests start the server by itself; they don't open an editor.
