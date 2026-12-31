"""Minimal fake OpenAI-whisper-compatible ASR server for smoke tests.

Stdlib-only. Accepts any POST (multipart audio upload) and returns a fixed
transcript, so the full worker pipeline (prepare/chunk/cleanup-off) can run
end-to-end without a real ASR provider key.

Run:  python3 scripts/fake_asr_server.py [port]   (default 18080)
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import sys


TEXT = "smoke transcript hello world"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        sys.stderr.write("[fake-asr] %s\n" % (format % args))

    def do_GET(self) -> None:
        if self.path in ("/health", "/v1/health", "/"):
            self._json(200, {"status": "ok"})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)  # discard audio bytes
        if "audio/transcriptions" in self.path:
            self._json(200, {"text": TEXT})
        else:
            self._json(404, {"error": "not found"})

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18080
    HTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
