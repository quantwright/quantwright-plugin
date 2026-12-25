# SPDX-License-Identifier: MIT
"""A small Pine language server. Standard input and output, no packages.

It sends the findings of `pine/lint.py` as diagnostics when a .pine file is opened, changed or saved,
from the same lint-rules.json as `qwk lint`. It is built on our own rules only, never on third-party
Pine tooling data. It reads the buffer the editor sends; it never reads TradingView.
Diagnostics are hints about look-ahead patterns. They are not a compile check.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pine import lint  # noqa: E402


def diagnostics(text: str, rules_path: Path | None = None) -> list[dict]:
    rules = lint.load_rules(rules_path or lint.default_rules_path())
    res = lint.lint_text(text, "pine", rules)
    if res["status"] != "checked":
        return []
    out = []
    for f in res["findings"]:
        ln = max(f["line"] - 1, 0)
        out.append({"range": {"start": {"line": ln, "character": 0}, "end": {"line": ln, "character": 1000}},
                    "severity": 2, "code": f["id"], "source": "qwk lint", "message": f["message"]})
    return out


def _read(stream):
    length = None
    while True:
        line = stream.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            break
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1])
    if length is None:
        return None
    return json.loads(stream.read(length).decode("utf-8"))


def _send(stream, msg: dict) -> None:
    body = json.dumps(msg).encode("utf-8")
    stream.write(b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
    stream.flush()


def serve(inp, out) -> int:
    docs: dict[str, str] = {}
    shutdown = False

    def publish(uri):
        try:
            diags = diagnostics(docs[uri])
        except Exception:  # fails open: a lint that breaks says nothing
            diags = []
        _send(out, {"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics",
                    "params": {"uri": uri, "diagnostics": diags}})

    while True:
        msg = _read(inp)
        if msg is None:
            return 0
        method, p = msg.get("method"), msg.get("params") or {}
        if method == "initialize":
            _send(out, {"jsonrpc": "2.0", "id": msg["id"], "result": {
                "capabilities": {"textDocumentSync": {"openClose": True, "change": 1, "save": {"includeText": True}}},
                "serverInfo": {"name": "qwk-pine-lsp"}}})
        elif method == "textDocument/didOpen":
            d = p["textDocument"]
            docs[d["uri"]] = d["text"]
            publish(d["uri"])
        elif method == "textDocument/didChange":
            uri = p["textDocument"]["uri"]
            docs[uri] = p["contentChanges"][-1]["text"]
            publish(uri)
        elif method == "textDocument/didSave":
            uri = p["textDocument"]["uri"]
            if "text" in p:
                docs[uri] = p["text"]
            if uri in docs:
                publish(uri)
        elif method == "textDocument/didClose":
            docs.pop(p["textDocument"]["uri"], None)
        elif method == "shutdown":
            shutdown = True
            _send(out, {"jsonrpc": "2.0", "id": msg["id"], "result": None})
        elif method == "exit":
            return 0 if shutdown else 1
        elif "id" in msg and method:
            _send(out, {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "not supported"}})


if __name__ == "__main__":
    sys.exit(serve(sys.stdin.buffer, sys.stdout.buffer))
