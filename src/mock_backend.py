"""A minimal OpenAI-compatible mock backend for local runs and tests.

Serves `/v1/chat/completions` with the request's own `model` echoed back, so
integration tests can assert which backend the router selected. Optionally
requires `Authorization: Bearer $EXPECTED_API_KEY` when that variable is set.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802 - http.server naming
        if self.path.rstrip("/") == "/healthz":
            raw = b'{"status": "ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):  # noqa: N802 - http.server naming
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        expected = os.environ.get("EXPECTED_API_KEY", "")
        supplied = self.headers.get("Authorization", "")
        if expected and supplied != f"Bearer {expected}":
            raw = b'{"error": "unauthorized"}'
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        try:
            request = json.loads(raw)
        except json.JSONDecodeError:
            request = {}
        # Echo the model back so the test can see which backend answered,
        # and report a deterministic usage so token accounting is testable.
        response = {
            "id": "mock",
            "model": request.get("model", "unknown"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "mock answer"}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3},
        }
        payload = json.dumps(response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):
        return


if __name__ == "__main__":
    listen = os.environ.get("MOCK_LISTEN", "127.0.0.1:8100")
    host, _, port = listen.rpartition(":")
    ThreadingHTTPServer((host or "127.0.0.1", int(port)), Handler).serve_forever()
