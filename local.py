"""Loopback-only simulator with the same state machine and service handlers."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

from src import router, services


class Memory:
    def __init__(self):
        self.state = router.initial()
        self.lock = threading.Lock()

    def read(self):
        with self.lock:
            return self.state

    def save(self, version, state):
        with self.lock:
            if self.state["version"] != version:
                return False
            self.state = state
            return True

    def invoke(self, level, data):
        return (services.full, services.degraded, services.minimum)[level - 1](
            data, None
        )


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/prod/service-api":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                return self.send_error(413)
            payload = self.rfile.read(size).decode()
        except ValueError:
            return self.send_error(400)
        result = self.server.invoke(payload)
        self.send_response(result["statusCode"])
        for key, value in result.get("headers", {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(result["body"].encode())


def local_call(memory, payload, **kwargs):
    return router.route(
        {"body": payload, "requestContext": {"requestId": str(uuid4())}},
        memory,
        **kwargs,
    )


if __name__ == "__main__":
    store = Memory()
    with ThreadingHTTPServer(("127.0.0.1", 8787), Handler) as server:
        server.invoke = lambda body: local_call(store, body)
        print(json.dumps({"url": "http://127.0.0.1:8787/prod/service-api"}))
        server.serve_forever()
