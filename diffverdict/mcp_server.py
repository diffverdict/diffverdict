"""Model Context Protocol server, so Claude (Desktop, Code, claude.ai) and other MCP clients can call
DiffVerdict as a tool. Pure stdlib JSON-RPC 2.0.

Transports
    stdio            `diffverdict mcp`  (newline-delimited JSON on stdin/stdout, logs on stderr)
    streamable HTTP  `POST /mcp` on `diffverdict serve` (JSON responses, no SSE stream)

Tools
    review_diff   review a unified diff passed in the call (both transports)
    review_git    review a branch of a local repository (stdio only: over HTTP it would let remote
                  callers read repositories on the server's disk)
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
from typing import Any, TextIO

from . import __version__, agent_review, gitutil, path_rules
from .config import DEFAULTS, ConfigError, load_config
from .diff_parser import parse_diff
from .engine import ReviewEngine
from .models import ReviewReport
from .reporters import to_agent, to_json, to_markdown

FORMATS = ("markdown", "json", "summary", "agent")
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST = PROTOCOL_VERSIONS[0]
MAX_BATCH = 16          # JSON-RPC batches (dropped from MCP in 2025-06-18, still accepted from older clients)

INSTRUCTIONS = (
    "DiffVerdict is a pull request gate. It scores a change on six pillars (security, risk, quality, "
    "testing, documentation, AI hygiene) and returns PASS, REVIEW (a human must sign off) or FAIL with "
    "every finding explained. Fix blocking and critical findings first. Don't silence rules or weaken "
    "tests to make it pass; ask the user before changing diffverdict.toml. Leave what only a person can decide to the person."
)

_FORMAT = {"type": "string", "enum": list(FORMATS), "default": "agent",
           "description": "agent: what to fix, how, what only a person can decide and, for review_git, what changed since the last run; "
                          "markdown: full report for a person; json: machine-readable report; summary: decision and findings only"}
_TITLE = {"type": "string", "description": "Pull request title (affects the documentation pillar)."}
_DESC = {"type": "string", "description": "Pull request description: what changed and why."}
_ALLOWED = {"type": "array", "items": {"type": "string"},
            "description": "The only paths the user allowed for this task, e.g. ['src/billing/**']. Any other changed file "
                           "asks for a review. Pass what the user said; don't guess it and don't widen it."}

TOOL_REVIEW_DIFF = {
    "name": "review_diff",
    "title": "Review a diff with DiffVerdict",
    "description": "Review a unified diff (output of `git diff`) and return DiffVerdict's decision "
                   "(pass / review / fail), score, risk level and findings.",
    "inputSchema": {
        "type": "object",
        "properties": {"diff": {"type": "string", "description": "Unified diff text."},
                       "title": _TITLE, "description": _DESC, "format": _FORMAT,
                       "branch": {"type": "string", "description": "Source branch name. On a hosted DiffVerdict, "
                                  "always pass it: repeated reviews of a branch then count as one pull request."},
                       "pr_url": {"type": "string", "description": "URL of the pull request, once it exists."},
                       "allowed_paths": _ALLOWED,
                       "agent_eval": {"type": "object", "description": "Optional agent-eval-kit results.json "
                                      "content: gate the change on the agent's eval results."},
                       "agent_eval_baseline": {"type": "object", "description": "Optional baseline results.json "
                                               "content to check for regressions."}},
        "required": ["diff"],
    },
    "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False},
}

TOOL_REVIEW_GIT = {
    "name": "review_git",
    "title": "Review a local branch with DiffVerdict",
    "description": "Review the current branch of a local git repository against its base branch "
                   "(default: the remote's default branch). Uses the diffverdict.toml of the commit the branch started from.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "Path to the repository (default: the server's working directory)."},
            "base": {"type": "string", "description": "Base branch or commit, e.g. origin/main (default: auto-detected)."},
            "include_uncommitted": {"type": "boolean", "default": True,
                                    "description": "Also review staged, unstaged and untracked changes, not just commits."},
            "allowed_paths": _ALLOWED,
            "title": _TITLE, "description": _DESC, "format": _FORMAT,
            "agent_eval_results": {"type": "string", "description": "Path (relative to the repo) of an agent-eval-kit "
                                   "results.json. Default: [pillars.agent_eval] results in diffverdict.toml."},
            "agent_eval_baseline": {"type": "string", "description": "Path of a baseline results.json."},
        },
    },
    "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False},
}


class ToolError(Exception):
    pass


def parse_json(raw: str | bytes) -> Any:
    """json.loads for input from strangers: anything that can't be handled later is a ValueError here.

    Very deep nesting raises RecursionError, and a lone surrogate ("\\ud800") is accepted by json but can't be
    encoded, so it would only fail when it is stored or sent back."""
    try:
        obj = json.loads(raw)
        text = raw if isinstance(raw, str) else raw.decode("utf-8", "surrogatepass")
        if re.search(r"\\u[dD][89a-fA-F]|[\ud800-\udfff]", text):
            json.dumps(obj, ensure_ascii=False).encode()
    except RecursionError:
        raise ValueError("nested too deeply") from None
    return obj


def summarize(r: ReviewReport) -> str:
    lines = [f"Decision: {r.decision.value.upper()}  score {r.score:.1f}/100  risk {r.risk_level}  "
             f"({r.stats['files']} files, +{r.stats['additions']} -{r.stats['deletions']})", ""]
    lines += [f"- {x}" for x in r.reasons]
    findings = sorted(r.findings, key=lambda f: -f.severity.rank)
    if findings:
        lines += ["", "Findings:"]
        for f in findings:
            loc = f"{f.file}:{f.line}" if f.file and f.line else (f.file or "PR")
            lines.append(f"- [{f.severity.value}{', blocking' if f.blocking else ''}] {f.rule} {loc}: {f.message}"
                         + (f" -> {f.suggestion}" if f.suggestion else ""))
    return "\n".join(lines)


def render(r: ReviewReport, fmt: str, since: Any = None) -> str:
    if fmt == "json":
        return to_json(r)
    if fmt == "summary":
        return summarize(r)
    if fmt == "agent":
        return to_agent(r, since=since)
    return to_markdown(r, max_findings=100)


class MCPServer:
    def __init__(self, config: dict[str, Any] | None = None, allow_git: bool = True,
                 config_is_explicit: bool = False, config_error: str = ""):
        self.config = config or load_config()
        self.config_error = config_error
        self.allow_git = allow_git
        self.config_is_explicit = config_is_explicit
        self.protocol = LATEST

    # -- tools ---------------------------------------------------------------------------------
    def tools(self) -> list[dict[str, Any]]:
        return [TOOL_REVIEW_DIFF] + ([TOOL_REVIEW_GIT] if self.allow_git else [])

    def call_tool(self, name: str, args: dict[str, Any]) -> str:
        fmt = args.get("format") or "agent"
        if fmt not in FORMATS:
            raise ToolError(f"unknown format {fmt!r}")
        if name == "review_diff":
            diff = args.get("diff")
            if not isinstance(diff, str) or not diff.strip():
                raise ToolError("'diff' must be a non-empty unified diff")
            files = parse_diff(diff)
            if not files:
                raise ToolError("nothing was reviewed: 'diff' holds no file changes. It must be the output of `git diff`; "
                                "check that the command that made it worked")
            if self.config_error:
                raise ToolError(f"nothing was reviewed: {self.config_error}")
            extras: dict[str, Any] = {}
            for key in ("agent_eval", "agent_eval_baseline"):
                val = args.get(key)
                if val is None:
                    continue
                if not isinstance(val, dict) or "overall" not in val.get("summary", {}):
                    raise ToolError(f"'{key}' must be the content of an agenteval results.json")
                extras[key] = val
            if (allowed := args.get("allowed_paths")) is not None:
                try:
                    path_rules.check_globs(allowed)
                except ValueError as e:
                    raise ToolError(str(e)) from None
                extras["outside"] = path_rules.outside(files, allowed)
            report = ReviewEngine(self.config).review_diff(diff, title=args.get("title") or "",
                                                           description=args.get("description") or "",
                                                           extras=extras)
            return render(report, fmt)
        if name == "review_git" and self.allow_git:
            return self._review_git(args, fmt)
        raise ToolError(f"unknown tool {name!r}")

    def _review_git(self, args: dict[str, Any], fmt: str) -> str:
        repo = args.get("repo") or "."
        if not gitutil.is_repo(repo):
            raise ToolError(f"{repo!r} is not a git repository")
        root = gitutil.toplevel(repo)
        uncommitted = args.get("include_uncommitted", True)
        try:
            done = agent_review.branch(root, args.get("base"), uncommitted, args.get("title") or "", args.get("description") or "",
                                       config=self.config if self.config_is_explicit else None, allowed=args.get("allowed_paths"),
                                       evals=(args.get("agent_eval_results"), args.get("agent_eval_baseline")))
        except (ConfigError, gitutil.GitError, ValueError) as e:
            raise ToolError(f"nothing was reviewed: {e}") from None
        if done is None:
            return f"No changes between {args.get('base') or 'the base branch'} and {'the working tree' if uncommitted else 'HEAD'}; nothing to review."
        notes = [n for n in (done.note, *done.scope.notes) if n]
        return f"Reviewed {done.scope.label} in {root}\n" + "".join(f"Note: {n}\n" for n in notes) + "\n" \
            + render(done.report, fmt, done.since)

    # -- JSON-RPC ------------------------------------------------------------------------------
    @staticmethod
    def _error(mid: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}

    def handle(self, msg: Any) -> Any:
        """Handle one decoded message (or a batch). Returns the response, or None for notifications."""
        if isinstance(msg, list):
            # every call in a batch can be a full review: bound the work one request can ask for
            if not msg or len(msg) > MAX_BATCH:
                return self._error(None, -32600, f"a batch must hold 1 to {MAX_BATCH} messages")
            out = [r for r in (self._handle_one(m) for m in msg) if r is not None]
            return out or None
        return self._handle_one(msg)

    def _handle_one(self, msg: Any) -> Any:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return self._error(None, -32600, "invalid request")
        if "method" not in msg:
            return None  # a response to a server request; we never send any
        mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
        if not isinstance(method, str) or not isinstance(params, dict):
            return None if "id" not in msg else self._error(mid, -32600, "invalid request")
        is_notification = "id" not in msg
        try:
            result = self._dispatch(method, params)
        except _RPCError as e:
            return None if is_notification else self._error(mid, e.code, str(e))
        except Exception as e:  # noqa: BLE001 - never kill the server on one bad call
            return None if is_notification else self._error(mid, -32603, f"internal error: {e}")
        return None if is_notification else {"jsonrpc": "2.0", "id": mid, "result": result}

    def _dispatch(self, method: str, params: dict[str, Any]) -> Any:
        if method == "initialize":
            requested = params.get("protocolVersion")
            self.protocol = requested if requested in PROTOCOL_VERSIONS else LATEST
            return {"protocolVersion": self.protocol,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "diffverdict", "title": "DiffVerdict", "version": __version__},
                    "instructions": INSTRUCTIONS}
        if method == "ping":
            return {}
        if method.startswith("notifications/"):
            return None
        if method == "tools/list":
            return {"tools": self.tools()}
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                raise _RPCError(-32602, "arguments must be an object")
            if name not in {t["name"] for t in self.tools()}:
                raise _RPCError(-32602, f"unknown tool {name!r}")
            try:
                text = self.call_tool(name, args)
                return {"content": [{"type": "text", "text": text}], "isError": False}
            except ToolError as e:
                return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        raise _RPCError(-32601, f"method not found: {method}")

    def handle_raw(self, raw: str | bytes) -> str | None:
        try:
            msg = parse_json(raw)
        except ValueError:
            return json.dumps(self._error(None, -32700, "parse error"))
        resp = self.handle(msg)
        return None if resp is None else json.dumps(resp, ensure_ascii=False)


class _RPCError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def serve_stdio(config: dict[str, Any] | None = None, stdin: TextIO | None = None,
                stdout: TextIO | None = None, config_is_explicit: bool = False) -> None:
    config_error = ""
    if config is None:
        try:
            config = load_config(search_dir=os.getcwd())
        except (ConfigError, OSError) as e:         # a client shows a server that stops only as "failed"
            config, config_error = copy.deepcopy(DEFAULTS), str(e)
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    server = MCPServer(config, allow_git=True, config_is_explicit=config_is_explicit,
                       config_error=config_error)
    print(f"diffverdict MCP server {__version__} on stdio", file=sys.stderr, flush=True)
    for line in stdin:
        if not line.strip():
            continue
        out = server.handle_raw(line)
        if out is not None:
            stdout.write(out + "\n")
            stdout.flush()
