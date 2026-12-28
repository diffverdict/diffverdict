"""Minimal stdlib HTTP server: web UI + JSON API.

    GET  /                    web UI
    GET  /healthz             liveness probe
    POST /api/review          {"diff": "...", "title": "...", "description": "..."} -> report JSON
    GET  /api/samples         list bundled mock PRs
    GET  /api/samples/<id>    one mock PR (diff + metadata)
    GET  /api/benchmark       run the benchmark and return metrics + per-case results
    GET  /api/backtest        saved backtest runs (benchmark/backtest/*.json), [] when there are none;
                              private-*.json runs are left out unless DIFFVERDICT_BACKTEST_PRIVATE=1
    POST /mcp                 Model Context Protocol (streamable HTTP, JSON responses; review_diff only)

Environment for /mcp:
    DIFFVERDICT_MCP_TOKEN      if set, require `Authorization: Bearer <token>`
    DIFFVERDICT_MCP_ORIGINS    comma-separated browser origins allowed to call /mcp (default: none;
                              requests without an Origin header, i.e. non-browser clients, are allowed)

Environment for /api/backtest:
    DIFFVERDICT_BACKTEST_PRIVATE  set to 1 to include private-*.json runs (backtests of private repositories:
                              they hold private PR titles and code evidence). Off by default because the
                              server may be exposed (--host 0.0.0.0, containers); the hosted platform never
                              serves them.

`diffverdict serve` listens on 127.0.0.1 unless --host / DIFFVERDICT_HOST says otherwise: /api/review, /mcp
(without DIFFVERDICT_MCP_TOKEN) and /api/benchmark are unauthenticated.
"""
from __future__ import annotations

import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any

from .benchmark import default_cases_dir, evaluate, load_cases
from .engine import ReviewEngine
from .mcp_server import MCPServer, parse_json
from .reporters import to_markdown

MAX_BODY = 5 * 1024 * 1024
MAX_DRAIN = 4 * MAX_BODY     # how much of an unwanted request body to read before answering
DRAIN_TIMEOUT = 5            # seconds without a byte
# the UI is one self-contained page: allow only same-origin requests and inline code/styles
UI_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; "
          "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def default_backtest_dir() -> str | None:
    """benchmark/backtest next to benchmark/cases (same resolution as benchmark.default_cases_dir).

    DIFFVERDICT_BACKTEST overrides it, like DIFFVERDICT_CASES does for the corpus.
    """
    env = os.environ.get("DIFFVERDICT_BACKTEST")
    if env and os.path.isdir(env):
        return env
    from . import benchmark
    here = Path(benchmark.__file__).resolve().parent.parent / "benchmark" / "backtest"
    return str(here) if here.is_dir() else None


PRIVATE_BACKTEST_PREFIX = "private-"  # same pattern .gitignore and .dockerignore keep local


def private_backtests_enabled() -> bool:
    return os.environ.get("DIFFVERDICT_BACKTEST_PRIVATE", "").strip().lower() in ("1", "true", "yes")


def load_backtests(directory: str | None, include_private: bool = False) -> list[dict[str, Any]]:
    """Every *.json run in `directory`, sorted by file name; [] if the directory doesn't exist.

    private-*.json runs (backtests of private repositories) are skipped unless include_private is set,
    so an HTTP endpoint never serves private PR titles by accident. Each run gets a "file" key (its file name). A file that can't be read or isn't a JSON object
    becomes {"file": ..., "error": ...} so one bad file doesn't hide the others.
    """
    if not directory or not os.path.isdir(directory):
        return []
    runs = []
    for f in sorted(Path(directory).glob("*.json")):
        if f.name.startswith(PRIVATE_BACKTEST_PREFIX) and not include_private:
            continue
        try:
            run = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as e:
            runs.append({"file": f.name, "error": f"unreadable backtest file: {e}"})
            continue
        if not isinstance(run, dict):
            runs.append({"file": f.name, "error": "expected a JSON object"})
            continue
        run.setdefault("file", f.name)
        runs.append(run)
    return runs


def content_length(value: str | None) -> int | None:
    """The request's Content-Length, or None when it is malformed or negative."""
    try:
        n = int(value or 0)
    except ValueError:
        return None
    return n if n >= 0 else None


def make_handler(config: dict[str, Any], allow_private_backtests: bool = True):
    """allow_private_backtests=False makes /api/backtest ignore DIFFVERDICT_BACKTEST_PRIVATE (the platform)."""
    engine = ReviewEngine(config)
    cases_dir = default_cases_dir()
    samples: list[list[dict[str, Any]]] = []
    mcp_token = os.environ.get("DIFFVERDICT_MCP_TOKEN", "")
    mcp_origins = {o.strip() for o in os.environ.get("DIFFVERDICT_MCP_ORIGINS", "").split(",") if o.strip()}

    class Handler(BaseHTTPRequestHandler):
        server_version = "DiffVerdict"
        body_read = False

        def log_message(self, fmt, *args):  # quieter logs
            if os.environ.get("DIFFVERDICT_ACCESS_LOG"):
                super().log_message(fmt, *args)

        def _read(self, n: int) -> bytes:
            self.body_read = True
            return self.rfile.read(n) if n else b""

        def _drain(self) -> None:
            """Read and drop a request body nobody read. Answering early and closing the connection would otherwise
            reset it, and the client would see a broken pipe instead of the 401 or 413. Bounded in size and time."""
            if self.body_read or self.command not in ("POST", "PUT", "PATCH", "DELETE"):
                return
            self.body_read = True
            left = min(content_length(self.headers.get("Content-Length")) or 0, MAX_DRAIN)
            conn = getattr(self, "connection", None)     # none behind WSGI
            try:
                if conn and left:
                    conn.settimeout(DRAIN_TIMEOUT)
                while left > 0:
                    chunk = self.rfile.read(min(left, 65536))
                    if not chunk:
                        break
                    left -= len(chunk)
            except OSError:
                pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json", headers: dict[str, str] | None = None):
            self._drain()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, obj: Any):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode())

        def _fail(self, status: int, code: str, message: str):
            """An error answer. The platform overrides it with its own shape, {"error": {"code", "message"}}."""
            self._json(status, {"error": message})

        def do_HEAD(self):
            """GET without the body: uptime monitors and link previews ask this way."""
            self.do_GET()

        def _samples(self) -> list[dict[str, Any]]:
            if not samples:      # read once: every page view of the playground asks for the list
                samples.append(load_cases(cases_dir) if cases_dir else [])
            return samples[0]

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/":
                html = resources.files("diffverdict").joinpath("static/index.html").read_bytes()
                return self._send(200, html, "text/html; charset=utf-8",
                                  {"Content-Security-Policy": UI_CSP, "Referrer-Policy": "no-referrer",
                                   "Cache-Control": "no-cache"})
            if path == "/healthz":
                return self._json(200, {"status": "ok"})
            if path == "/api/samples":
                return self._json(200, [{"id": c["id"], "title": c["title"], "expected": c["expected"],
                                         "set": c["set"]} for c in self._samples()])
            if path.startswith("/api/samples/"):
                cid = path.rsplit("/", 1)[-1]
                for c in self._samples():
                    if c["id"] == cid:
                        return self._json(200, c)
                return self._json(404, {"error": "unknown sample"})
            if path == "/mcp":
                self.send_response(405)
                self.send_header("Allow", "POST")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            if path == "/api/benchmark":
                if not cases_dir:
                    return self._json(404, {"error": "no corpus bundled"})
                return self._json(200, evaluate(load_cases(cases_dir), engine))
            if path == "/api/backtest":  # resolved per request: runs are added while the server is up
                include_private = allow_private_backtests and private_backtests_enabled()
                return self._json(200, load_backtests(default_backtest_dir(), include_private))
            return self._json(404, {"error": "not found"})

        def _mcp(self, raw: bytes):
            origin = self.headers.get("Origin")
            if origin and origin not in mcp_origins:  # DNS-rebinding / cross-site protection
                return self._json(403, {"error": "origin not allowed"})
            if mcp_token:
                auth = self.headers.get("Authorization", "")
                if not hmac.compare_digest(auth.encode(), f"Bearer {mcp_token}".encode()):
                    return self._json(401, {"error": "unauthorized"})
            # one server per request: stateless, and review_git is never exposed over HTTP
            out = MCPServer(config, allow_git=False).handle_raw(raw)
            if out is None:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            return self._send(200, out.encode())

        def do_POST(self):
            path = self.path.split("?")[0]
            if path not in ("/api/review", "/mcp"):
                return self._json(404, {"error": "not found"})
            n = content_length(self.headers.get("Content-Length"))
            if n is None:   # a negative length would make rfile.read() buffer the whole stream
                return self._fail(400, "bad_length", "invalid Content-Length")
            if n > MAX_BODY:
                return self._fail(413, "too_large", "payload too large")
            if path == "/mcp":
                return self._mcp(self._read(n))
            try:
                body = parse_json(self._read(n) or b"{}")
                diff = body["diff"]
            except (ValueError, KeyError, TypeError):
                return self._fail(400, "invalid_json", "expected JSON body with a 'diff' field")
            title, description = body.get("title") or "", body.get("description") or ""
            if not all(isinstance(v, str) for v in (diff, title, description)):
                return self._fail(400, "invalid", "'diff', 'title' and 'description' must be strings")
            out = self._evaluate(diff, title, description)
            return None if out is None else self._json(200, out)

        def _evaluate(self, diff: str, title: str, description: str) -> dict[str, Any] | None:
            """The report for /api/review; None when an override has already answered the request."""
            report = engine.review_diff(diff, title=title, description=description)
            out = report.to_dict()
            out["markdown"] = to_markdown(report)
            return out

    return Handler


class FastHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer without the reverse-DNS lookup (getfqdn) that can stall startup for seconds."""
    daemon_threads = True

    def server_bind(self):
        import socketserver
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = host, port


def serve(host: str, port: int, config: dict[str, Any]) -> None:
    httpd = FastHTTPServer((host, port), make_handler(config))
    print(f"DiffVerdict listening on http://{host}:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
