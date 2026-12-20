"""Client for a hosted DiffVerdict (DiffVerdict Cloud or a self-hosted `diffverdict platform`).

    from diffverdict.client import DiffVerdictClient
    dv = DiffVerdictClient("https://diffverdict.example.com", api_key="dvk_...")
    result = dv.review(diff, project="api", title="Add rate limiting", pr_url="https://...")
    print(result["decision"], result["url"])

The CLI uses this when DIFFVERDICT_SERVER (or --server) is set: `diffverdict review` and `diffverdict ci` then
send the diff to the server, which applies the project's central policy and records the review.
Environment: DIFFVERDICT_SERVER, DIFFVERDICT_API_KEY, DIFFVERDICT_PROJECT.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from . import __version__

LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


class _SameOriginRedirects(urllib.request.HTTPRedirectHandler):
    """urllib keeps the Authorization header on redirects, so a redirect to another host would hand it the
    API key. The API never redirects across origins; refuse it instead of following."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201 - urllib API
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if (old.scheme, old.hostname, old.port) != (new.scheme, new.hostname, new.port):
            raise urllib.error.HTTPError(req.full_url, code, f"refusing a redirect to another origin ({newurl})",
                                         headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SameOriginRedirects)


class ClientError(RuntimeError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{message} (HTTP {status}, {code})")
        self.status, self.code, self.message = status, code, message


class DiffVerdictClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None, timeout: float = 120.0):
        self.base_url = (base_url or os.environ.get("DIFFVERDICT_SERVER") or "").rstrip("/")
        self.api_key = api_key or os.environ.get("DIFFVERDICT_API_KEY") or ""
        self.timeout = timeout
        if not self.base_url:
            raise ClientError(0, "config", "no server URL: pass base_url or set DIFFVERDICT_SERVER")
        if not self.api_key:
            raise ClientError(0, "config", "no API key: pass api_key or set DIFFVERDICT_API_KEY")
        parts = urlsplit(self.base_url)
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise ClientError(0, "config", f"server URL must be an absolute https URL, not {self.base_url!r}")
        # compare the parsed host: a substring test let http://localhost.example.com through
        if parts.scheme == "http" and parts.hostname not in LOOPBACK_HOSTS:
            raise ClientError(0, "config", "refusing to send an API key over plain http; use https")

    def request(self, method: str, path: str, body: Any = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
            "Accept": "application/json", "User-Agent": f"diffverdict-client/{__version__}"})
        try:
            with _OPENER.open(req, timeout=self.timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw and "json" in r.headers.get("Content-Type", "") else raw.decode()
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read()).get("error", {})
            except ValueError:
                err = {}
            finally:
                e.close()
            if not isinstance(err, dict):
                err = {"message": str(err)}
            raise ClientError(e.code, err.get("code", "http_error"), err.get("message", e.reason)) from None
        except urllib.error.URLError as e:
            raise ClientError(0, "network", f"can't reach {self.base_url}: {e.reason}") from None

    def review(self, diff: str, project: str | None = None, title: str = "", description: str = "",
               **meta: Any) -> dict[str, Any]:
        body = {"diff": diff, "title": title, "description": description,
                "project": project or os.environ.get("DIFFVERDICT_PROJECT") or ""}
        body.update({k: v for k, v in meta.items() if v not in (None, "")})
        return self.request("POST", "/api/v1/reviews", body)

    def reviews(self, **filters: Any) -> dict[str, Any]:
        from urllib.parse import urlencode
        q = urlencode({k: v for k, v in filters.items() if v})
        return self.request("GET", "/api/v1/reviews" + (f"?{q}" if q else ""))

    def stats(self, project: str = "", days: int = 30) -> dict[str, Any]:
        return self.request("GET", f"/api/v1/stats?days={days}" + (f"&project={project}" if project else ""))
