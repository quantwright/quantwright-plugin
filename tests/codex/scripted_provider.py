# SPDX-License-Identifier: MIT
"""A scripted stand-in for the Responses API on 127.0.0.1, so Codex runs its real tool and hook code with no model.

    python scripted_provider.py <dir>

<dir>/script.json is a list of answers, one per model request; each answer is a list of items:
  {"type": "message", "text": ...}
  {"type": "function_call", "name": ..., "arguments": {...}, "namespace": "mcp__<server>"}   (namespace optional)
  {"type": "custom_tool_call", "name": "apply_patch", "input": "<patch>"}
Requests past the script get "(script ended)". The port goes to <dir>/port; each request body to <dir>/req-N.json.
Standard library only; it binds 127.0.0.1 and contacts nothing.
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer

D = sys.argv[1] if __name__ == "__main__" else ""
lock = threading.Lock()
state = {"n": 0}


def _done(rid):
    return {"type": "response.completed", "response": {"id": rid, "usage": {
        "input_tokens": 0, "input_tokens_details": None, "output_tokens": 0, "output_tokens_details": None,
        "total_tokens": 0}}}


def _item(n, i, it):
    if it["type"] == "message":
        return {"type": "message", "role": "assistant", "id": f"m{n}_{i}",
                "content": [{"type": "output_text", "text": it["text"]}]}
    if it["type"] == "function_call":
        item = {"type": "function_call", "call_id": f"c{n}_{i}", "name": it["name"],
                "arguments": json.dumps(it["arguments"])}
        if it.get("namespace"):
            item["namespace"] = it["namespace"]
        return item
    if it["type"] == "custom_tool_call":
        return {"type": "custom_tool_call", "call_id": f"c{n}_{i}", "name": it["name"], "input": it["input"]}
    return it["raw"]


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        data = json.dumps({"models": [], "data": []}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        with lock:
            n = state["n"]
            state["n"] += 1
            with open(os.path.join(D, f"req-{n}.json"), "wb") as f:
                f.write(body)
            with open(os.path.join(D, "script.json"), encoding="utf-8") as f:
                script = json.load(f)
        items = script[n] if n < len(script) else [{"type": "message", "text": "(script ended)"}]
        rid = f"resp_{n}"
        events = [{"type": "response.created", "response": {"id": rid}}]
        events += [{"type": "response.output_item.done", "item": _item(n, i, it)} for i, it in enumerate(items)]
        events.append(_done(rid))
        data = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Local(ThreadingHTTPServer):
    def server_bind(self):  # http.server asks the network for this computer's name; on macOS that can take half a minute
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


if __name__ == "__main__":
    srv = Local(("127.0.0.1", 0), H)
    with open(os.path.join(D, "port"), "w") as f:
        f.write(str(srv.server_address[1]))
    srv.serve_forever()
