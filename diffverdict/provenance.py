"""AI provenance: which coding agents a change declares it came from.

Guessing AI authorship from the code itself is unreliable (Sonar dropped its detector in 2026). Agents declare
themselves instead: `Co-authored-by:` trailers (Claude Code, Copilot, Cursor, Codex, Gemini, Jules, Devin,
Aider, Amp, Windsurf, OpenHands ...), "Generated with ..." footers in the PR description, agent bot accounts
as PR authors, and Git AI notes (`refs/notes/ai`). This module reads those declarations, so the platform can
split pass rates, findings and defect risk by AI-assisted vs human-written code and by agent.

It never changes a decision: what's declared is reported (`report.stats["provenance"]`), not judged.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

# agent id -> patterns over a co-author trailer value, a footer line, or an author login. Order: specific first.
AGENTS: list[tuple[str, str, re.Pattern[str]]] = [
    (aid, label, re.compile(rx, re.I)) for aid, label, rx in [
        # human first names (Claude, Jules, Devin, Junie) only count with the agent's account or address
        ("claude-code", "Claude Code", r"noreply@anthropic\.com|claude\[bot\]|claude\.com/claude-code|\bclaude code\b|"
                                       r"^claude (?:opus|sonnet|haiku|fable)\b[\w. -]*\s*(?:<|$)"),
        ("copilot", "GitHub Copilot", r"\bcopilot\b|copilot-swe-agent"),
        ("cursor", "Cursor", r"cursoragent@cursor\.com|\bcursor agent\b|cursor\[bot\]|^cursor\s*(?:<|$)|"
                             r"made-with:\s*cursor"),
        ("codex", "OpenAI Codex", r"\bcodex\b|chatgpt-codex-connector"),
        ("gemini", "Gemini", r"gemini-code-assist|gemini-cli|^gemini\b"),
        ("jules", "Jules", r"google-labs-jules|jules\[bot\]"),
        ("devin", "Devin", r"devin-ai-integration|\bdevin ai\b"),
        ("aider", "Aider", r"aider\.chat|\(aider\)|^aider\b"),
        ("amp", "Amp", r"ampcode\.com"),
        ("windsurf", "Windsurf", r"\bwindsurf\b|\bcodeium\b"),
        ("openhands", "OpenHands", r"\bopenhands\b|all-hands\.dev"),
        ("factory", "Factory", r"factory-droid|\bfactory droid\b"),
        ("cline", "Cline", r"cline\[bot\]|cline\.bot"),
        ("q-developer", "Amazon Q Developer", r"amazon q developer|amazon-q-developer"),
        ("junie", "Junie", r"junie\[bot\]|jetbrains junie|junie@jetbrains"),
    ]
]
LABELS = {aid: label for aid, label, _ in AGENTS} | {"mcp": "Agent over MCP"}
TRAILER = re.compile(r"^\s*(co-authored-by|generated-by|assisted-by|ai-assisted|made-with|x-ai-agent)\s*:\s*(.+)$",
                     re.I | re.M)
FOOTER = re.compile(r"(?:🤖\s*)?generated (?:with|by)\s+\[?([^\]\n(]{2,40})|"
                    r"(?:co-)?authored (?:with|by)\s+\[?([^\]\n(]{2,40})", re.I)


def _agent(text: str) -> str | None:
    return next((aid for aid, _, rx in AGENTS if rx.search(text)), None)


def detect(commit_messages: Iterable[str] = (), description: str = "", author: str = "",
           notes: Iterable[str] = (), caller: str | None = None) -> dict[str, Any]:
    """{"ai_assisted": bool, "agents": [ids], "signals": [short descriptions]} from what the change declares.
    `caller`: the name an agent gave when it asked for the review over MCP, "" if it gave none."""
    agents: list[str] = []
    signals: list[str] = []

    def hit(aid: str | None, why: str) -> None:
        if aid and aid not in agents:
            agents.append(aid)
        if aid and why not in signals:
            signals.append(why)

    for msg in commit_messages:
        for m in TRAILER.finditer(msg or ""):
            key, value = m.group(1).lower(), m.group(2).strip()
            aid = _agent(value)
            if aid:
                hit(aid, f"{key} trailer: {LABELS[aid]}")
            elif key in ("generated-by", "assisted-by", "ai-assisted", "x-ai-agent") and value.lower() not in (
                    "no", "false", "none", "0"):
                hit("other", f"{key} trailer")
        for m in FOOTER.finditer(msg or ""):
            hit(_agent(m.group(1) or m.group(2) or ""), "commit footer")
    for m in FOOTER.finditer(description or ""):
        hit(_agent(m.group(1) or m.group(2) or ""), "PR description")
    for m in TRAILER.finditer(description or ""):
        hit(_agent(m.group(2)), "PR description trailer")
    if author:
        hit(_agent(author), "PR author")
    for n in notes:
        if n.strip():
            hit(_agent(n) or "other", "git-ai note")
    if caller is not None:
        aid = _agent(caller)
        if aid or not agents:
            hit(aid or "mcp", "reviewed over MCP")
    return {"ai_assisted": bool(agents), "agents": agents, "signals": signals}


def label(aid: str) -> str:
    return LABELS.get(aid, "Other agent")
