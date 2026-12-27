"""Loopback-only Messages fixture for real clients. No request or header logging."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Messages(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data: dict, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply({"data": [], "has_more": False})

    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= 4 * 1024 * 1024:
            self.reply({"error": "unexpected request size"}, 400)
            return
        data = json.loads(self.rfile.read(size))
        path = self.path.partition("?")[0]
        if path.endswith("/count_tokens"):
            self.reply({"input_tokens": 42})
            return
        if not path.endswith("/messages"):
            self.reply({"error": "unexpected endpoint"}, 404)
            return
        turn = self.server.turn
        text = f"HUD-REPLY-{turn}"
        usage = {
            "input_tokens": 12000 if turn == 1 else 72000,
            "output_tokens": 4,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        }
        message = {
            "id": f"msg_local_{turn}",
            "type": "message",
            "role": "assistant",
            "model": data.get("model", "test"),
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": usage,
        }
        if not data.get("stream"):
            self.reply(
                {
                    **message,
                    "content": [{"type": "text", "text": text}],
                    "stop_reason": "end_turn",
                }
            )
            return
        self.server.streams.add(turn)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("anthropic-ratelimit-unified-status", "allowed")
        for label, value, seconds in (("5h", 0.24, 18000), ("7d", 0.41, 604800)):
            key = f"anthropic-ratelimit-unified-{label}-"
            self.send_header(key + "status", "allowed")
            self.send_header(key + "utilization", str(value))
            self.send_header(key + "reset", str(int(time.time()) + seconds))
        self.end_headers()
        for event in (
            {"type": "message_start", "message": message},
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": text},
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 4},
            },
            {"type": "message_stop"},
        ):
            self.wfile.write(
                f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
            )
            self.wfile.flush()


class Gateway(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Messages)
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.turn = 1
        self.streams = set()
        self.worker = threading.Thread(target=self.serve_forever, daemon=True)

    def start(self):
        # Start after spawning the terminal to avoid forking with a live thread.
        self.worker.start()

    def __exit__(self, *args):
        if self.worker.is_alive():
            self.shutdown()
            self.worker.join(timeout=2)
        self.server_close()
