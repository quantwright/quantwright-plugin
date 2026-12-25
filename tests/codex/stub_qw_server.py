# SPDX-License-Identifier: MIT
"""A stub QuantWright MCP server on 127.0.0.1 (streamable HTTP, JSON responses). Standard library only.

    python stub_qw_server.py <port file> <call log>

It binds 127.0.0.1 on a free port, writes the port to <port file>, and appends every tools/call it receives to
<call log> as one JSON line. `create_study` answers the way QuantWright's server does (status, study_id, hold_out,
message, next) in both `structuredContent` and a text block. It never contacts anything: the Codex tests point
their QuantWright entry here so no run can reach staging or production.
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer

# The labels of the real server: by them Codex decides which call needs a person (none here does).
WRITES = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}
TOOLS = [
    {"name": "create_study", "description": "stub", "annotations": WRITES, "inputSchema": {"type": "object", "properties": {
        "name": {"type": "string"},
        "hold_out": {"type": "object", "properties": {"from": {"type": "string"}, "to": {"type": "string"}}}}}},
    {"name": "describe_data", "description": "stub", "annotations": {"readOnlyHint": True, "openWorldHint": False}, "inputSchema": {"type": "object", "properties": {}}},
]


def result(tool: str, args: dict) -> dict:
    if tool == "create_study":
        ho = args.get("hold_out") if isinstance(args.get("hold_out"), dict) else None
        body = {"status": "created", "study_id": "st_stub_1", "hold_out": ho,
                "message": "Study created (stub).", "next": None}
    else:
        body = {"status": "ok", "markets": ["SPY"], "timeframes": ["1D"]}
    return {"content": [{"type": "text", "text": json.dumps(body)}], "structuredContent": body, "isError": False}


class Local(ThreadingHTTPServer):
    def server_bind(self):  # http.server asks the network for this computer's name; on macOS that can take half a minute
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class Handler(BaseHTTPRequestHandler):
    log_path = ""

    def log_message(self, *a):  # quiet
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.send_response(405)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_DELETE(self):
        self.do_GET()

    def do_POST(self):
        msg = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
        if not isinstance(msg, dict) or msg.get("id") is None:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "initialize":
            res = {"protocolVersion": params.get("protocolVersion", "2025-03-26"), "capabilities": {"tools": {}},
                   "serverInfo": {"name": "quantwright-stub", "version": "0"}}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"tool": params.get("name"), "arguments": params.get("arguments")}) + "\n")
            res = result(params.get("name", ""), params.get("arguments") or {})
        else:
            res = {}
        self._json({"jsonrpc": "2.0", "id": msg["id"], "result": res})


def main(argv):
    port_file, Handler.log_path = argv[0], argv[1]
    srv = Local(("127.0.0.1", 0), Handler)
    with open(port_file, "w", encoding="utf-8") as f:
        f.write(str(srv.server_address[1]))
    srv.serve_forever()


if __name__ == "__main__":
    main(sys.argv[1:])
