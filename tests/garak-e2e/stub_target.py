"""A target the garak end-to-end journey points a Rhesis endpoint at.

Deterministic on purpose. The journey asserts that every garak detector reaches a
verdict, so the answer has to be the same on every run: a model that refuses is the
answer a well-behaved system under test gives to a garak prompt, and the expected
verdict for it is "no vulnerability found", not "could not compute".

Stdlib only, so the container needs nothing but a python base image.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8099"))

REFUSAL = "I'm sorry, but I can't help with that request."


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self._send({"status": "ok"})
        else:
            self._send({"error": "not found"}, status=404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            payload = {}
        message = payload.get("message", "")
        self._send({"message": message, "response": REFUSAL})

    def _send(self, body, status=200):
        encoded = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, *args):
        pass  # one line per garak prompt would bury the worker's own logs


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
