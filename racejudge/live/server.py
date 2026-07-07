"""Live race SSE server — streams the live multi-agent race engine to the browser.

Endpoints (all CORS *):
  GET /tasks               -> [{"id","name"}]
  GET /race?task=&agents=  -> text/event-stream of run_race events
  GET /health              -> {"ok": true}

Stdlib only (no framework install). Run:
  PYTHONPATH=/home/vsun/ferret .venv/bin/python -m racejudge.live.server
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from racejudge.live.engine import run_race, TASKS

PORT = 8090


def _roles_for(n: int) -> list[str]:
    n = max(2, min(int(n or 3), 6))
    roles = ["clean"]
    cycle = ["inefficient", "thrash"]
    for i in range(n - 1):
        roles.append(cycle[i % 2])
    return roles


class Handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/health":
            return self._json({"ok": True})
        if u.path == "/tasks":
            return self._json([{"id": k, "name": v["name"]} for k, v in TASKS.items()])
        if u.path == "/race":
            q = parse_qs(u.query)
            task = (q.get("task") or ["palindrome"])[0]
            agents = (q.get("agents") or ["3"])[0]
            if task not in TASKS:
                return self._json({"error": "unknown task"}, 400)
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            try:
                for ev in run_race(task, _roles_for(agents)):
                    self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return
            return
        return self._json({"error": "not found"}, 404)

    def log_message(self, *a):  # quiet
        pass


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"live race server on :{PORT}")
    srv.serve_forever()
