"""Draw the documentation diagrams in docs/images/ (how-it-works, verdicts, one flow per integration).

Plain SVG written by hand rather than a diagram tool, so they stay sharp, small and diffable:

    python3 scripts/doc_diagrams.py docs/images

example-report.png is not drawn here: it is real `review --format markdown` output rendered with headless Chrome.
"""
from __future__ import annotations

import sys
from pathlib import Path
from xml.sax.saxutils import escape

INK, MUTED, LINE, BG, CARD = "#1f2328", "#59636e", "#d0d7de", "#ffffff", "#f6f8fa"
BLUE, GREEN, AMBER, RED = "#0969da", "#1a7f37", "#9a6700", "#cf222e"
GREEN_BG, AMBER_BG, RED_BG, BLUE_BG = "#dafbe1", "#fff8c5", "#ffebe9", "#ddf4ff"
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"


def svg(w: int, h: int, body: list[str], title: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="{escape(title)}">\n<title>{escape(title)}</title>\n'
            f'<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{MUTED}"/></marker></defs>\n'
            f'<rect width="{w}" height="{h}" rx="12" fill="{BG}" stroke="{LINE}"/>\n' + "\n".join(body) + "\n</svg>\n")


def text(x, y, s, size=14, color=INK, weight="normal", anchor="start", mono=False) -> str:
    fam = MONO if mono else FONT
    return (f'<text x="{x}" y="{y}" font-family="{fam}" font-size="{size}" fill="{color}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{escape(s)}</text>')


def box(x, y, w, h, fill=CARD, stroke=LINE, rx=10) -> str:
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}"/>'


def arrow(x1, y1, x2, y2) -> str:
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{MUTED}" stroke-width="2" marker-end="url(#a)"/>'


def chip(x, y, w, label, fg, bg, size=13, h=26) -> str:
    return box(x, y, w, h, fill=bg, stroke=fg, rx=13) + text(x + w / 2, y + h / 2 + size / 2 - 2, label, size, fg,
                                                                "bold", "middle")


def how_it_works() -> str:
    W, H = 1180, 470
    b = [text(30, 44, "How DiffVerdict reviews a pull request", 22, INK, "bold"),
         text(30, 68, "Same engine everywhere: the CLI, every CI integration, the MCP server and DiffVerdict Cloud.",
              14, MUTED)]
    cols = [(30, "1  Input"), (262, "2  Understand"), (520, "3  Score six pillars"), (790, "4  Decide"),
            (1010, "5  Verdict")]
    for x, t in cols:
        b.append(text(x, 104, t, 13, BLUE, "bold"))
    # 1 input
    b.append(box(30, 116, 200, 230))
    for i, s in enumerate(["The diff (base...head)", "PR title", "PR description", "Commit messages",
                           "Optional: git history,", "eval results, SARIF", "from other scanners"]):
        b.append(text(46, 146 + i * 27, s, 14, INK if i < 4 else MUTED))
    b.append(arrow(232, 231, 258, 231))
    # 2 understand
    b.append(box(262, 116, 232, 230))
    for i, s in enumerate(["Parse files and hunks", "Classify: code, test, docs,", "  config, generated",
                           "Mask comments and strings", "Detect moved code", "Trace user input to sinks",
                           "Redact secrets"]):
        b.append(text(278, 146 + i * 27, s, 14))
    b.append(arrow(496, 231, 516, 231))
    # 3 pillars
    pillars = [("Security", "30%"), ("Risk & blast radius", "20%"), ("Testing", "20%"), ("Code quality", "15%"),
               ("AI hygiene", "10%"), ("Documentation & intent", "5%")]
    b.append(box(520, 116, 246, 230))
    for i, (n, wgt) in enumerate(pillars):
        y = 128 + i * 30
        b.append(box(532, y, 222, 24, fill=BG, rx=6))
        b.append(text(542, y + 17, n, 13))
        b.append(text(744, y + 17, wgt, 13, MUTED, anchor="end"))
    b.append(text(532, 326, "Optional: LLM review, agent evals", 12, MUTED))
    b.append(arrow(768, 231, 786, 231))
    # 4 decide
    b.append(box(790, 116, 196, 230))
    b.append(text(806, 146, "Weighted score 0-100", 14, INK, "bold"))
    b.append(text(806, 168, "(risk-adjusted threshold)", 12, MUTED))
    b.append(text(806, 202, "Gates, stricter only:", 14, INK, "bold"))
    for i, s in enumerate(["blocking or critical", "  finding  ->  FAIL", "high finding, weak pillar",
                           "  or low score -> REVIEW", "otherwise  ->  PASS"]):
        b.append(text(806, 226 + i * 22, s, 13))
    b.append(arrow(988, 231, 1006, 231))
    # 5 verdict
    b.append(chip(1010, 150, 140, "PASS", GREEN, GREEN_BG, 15, 34))
    b.append(chip(1010, 214, 140, "REVIEW", AMBER, AMBER_BG, 15, 34))
    b.append(chip(1010, 278, 140, "FAIL", RED, RED_BG, 15, 34))
    # outputs
    b.append(box(30, 370, 1120, 72, fill=BLUE_BG, stroke=BLUE))
    b.append(text(48, 398, "Where the verdict goes", 14, BLUE, "bold"))
    b.append(text(48, 424, "PR / MR comment (updated in place)  ·  inline annotations  ·  SARIF, GitLab Code "
                           "Quality, JUnit, reviewdog  ·  exit code 0 pass, 1 fail, 2 review  ·  labels, "
                           "reviewers, approval (opt-in)", 13))
    return svg(W, H, b, "How DiffVerdict reviews a pull request")


def verdicts() -> str:
    W, H = 1000, 210
    b = [text(30, 40, "Three possible answers", 20, INK, "bold")]
    cards = [("PASS", GREEN, GREEN_BG, ["Safe to merge on the evidence.", "Check is green.", "Exit code 0."]),
             ("REVIEW", AMBER, AMBER_BG, ["A human should look first.", "Green with a warning (or red", "with fail-on: review). Exit 0/2."]),
             ("FAIL", RED, RED_BG, ["Blocking or critical finding,", "or a very low score.", "Check is red. Exit code 1."])]
    for i, (t, fg, bg, lines) in enumerate(cards):
        x = 30 + i * 320
        b.append(box(x, 60, 300, 126, fill=bg, stroke=fg))
        b.append(text(x + 18, 92, t, 18, fg, "bold"))
        for j, s in enumerate(lines):
            b.append(text(x + 18, 120 + j * 22, s, 14))
    return svg(W, H, b, "PASS, REVIEW and FAIL")


def flow(name: str, steps: list[tuple[str, list[str]]], rule: str, review: str) -> str:
    W, H = 1100, 290
    b = [text(30, 40, f"DiffVerdict on {name}", 20, INK, "bold")]
    n = len(steps)
    gap, bw = 28, (1040 - 28 * (n - 1)) / n
    for i, (title, lines) in enumerate(steps):
        x = 30 + i * (bw + gap)
        b.append(box(x, 62, bw, 136))
        b.append(f'<circle cx="{x + 24}" cy="{88}" r="13" fill="{BLUE}"/>')
        b.append(text(x + 24, 93, str(i + 1), 13, "#ffffff", "bold", "middle"))
        b.append(text(x + 46, 93, title, 15, INK, "bold"))
        for j, s in enumerate(lines):
            b.append(text(x + 18, 124 + j * 22, s, 13, MUTED if s.startswith("(") else INK))
        if i < n - 1:
            b.append(arrow(x + bw + 2, 130, x + bw + gap - 2, 130))
    b.append(box(30, 216, 1040, 54, fill=CARD))
    b.append(chip(46, 230, 70, "FAIL", RED, RED_BG, 12))
    b.append(text(126, 248, rule, 13))
    b.append(chip(580, 230, 84, "REVIEW", AMBER, AMBER_BG, 12))
    b.append(text(674, 248, review, 13))
    return svg(W, H, b, f"DiffVerdict on {name}")


FLOWS = {
    "github": ("GitHub Actions",
               [("Open a PR", ["on: pull_request", "(forks too, read-only)"]),
                ("Action runs", ["uses: diffverdict/action@v7", "fetches the pinned engine"]),
                ("Review", ["base...head, title,", "description, commits"]),
                ("Results", ["PR comment, annotations,", "job summary, SARIF"])],
               "red check; blocks merge when the check is required", "green with a warning"),
    "gitlab": ("GitLab CI",
               [("Open an MR", ["merge_request_event", "pipeline"]),
                ("diffverdict job", ["include: remote template", "pip installs the release"]),
                ("Review", ["base...head, MR title", "and description"]),
                ("Results", ["MR note, Code Quality", "widget, report artifact"])],
               "red pipeline; blocks with Pipelines must succeed", "orange: passed with warnings"),
    "bitbucket": ("Bitbucket Pipelines",
                  [("Open a PR", ["pipelines:", "pull-requests"]),
                   ("DiffVerdict step", ["python:3.12 image,", "pip installs the release"]),
                   ("Review", ["base...head, PR title", "and description"]),
                   ("Results", ["Code Insights report,", "PR comment, Tests tab"])],
                  "failed build; blocks with a merge check", "passes, warning in the log"),
    "azure": ("Azure Pipelines",
              [("Open a PR", ["build validation", "branch policy"]),
               ("Pipeline runs", ["own small pipeline,", "pip installs the release"]),
               ("Review", ["base...head, PR title", "and description"]),
               ("Results", ["PR thread, build issues,", "Tests tab, variables"])],
              "failed build; blocks when the policy is Required", "succeeded with issues (orange)"),
    "jenkins": ("Jenkins",
                [("Open a PR", ["Multibranch Pipeline", "builds the PR"]),
                 ("diffverdict()", ["shared-library step", "pip installs the release"]),
                 ("Review", ["base...head, PR title", "and description"]),
                 ("Results", ["PR comment, JUnit Tests,", "diffverdict.md artifact"])],
                "failed build; require the check on your Git host", "build marked unstable (yellow)"),
    "circleci": ("CircleCI",
                 [("Open a PR", ["Only build pull", "requests: on"]),
                  ("diffverdict job", ["cimg/python image,", "pip installs the release"]),
                  ("Review", ["base...head, PR title", "and description"]),
                  ("Results", ["PR comment, Tests tab,", "report artifact"])],
                 "failed job; require the check on your Git host", "job passes, warning in the log"),
    "gitea": ("Gitea / Forgejo Actions",
              [("Open a PR", ["Actions enabled", "on the repository"]),
               ("Action runs", ["uses: diffverdict/action@v7", "(or a local mirror)"]),
               ("Review", ["base...head, title,", "description, commits"]),
               ("Results", ["PR comment via the", "Gitea API, status check"])],
              "red check; blocks via branch protection", "green with a warning"),
    "git-hooks": ("your machine (git hooks)",
                  [("git commit", ["pre-commit hook:", "the staged changes"]),
                   ("git push", ["pre-push hook: every", "commit being pushed"]),
                   ("Review", ["runs locally,", "nothing leaves the machine"])],
                  "the commit or push is stopped, with the findings", "report printed, commit goes ahead"),
    "claude-code": ("Claude Code",
                    [("Claude pushes", ["git push, gh pr create,", "glab mr create"]),
                     ("Push gate", ["plugin hook reviews", "the branch first"]),
                     ("Review", ["also on demand:", "/diffverdict:review"]),
                     ("Fix", ["Claude reads the findings", "and fixes them"])],
                    "the push is blocked; Claude gets the findings", "you are asked whether to go on"),
    "claude-ai": ("claude.ai (skill)",
                  [("Upload the skill", ["Settings -> Capabilities", "-> Skills, once"]),
                   ("Paste a diff", ["or upload a .diff /", ".patch file"]),
                   ("Skill runs", ["in Claude's code", "sandbox, no server"]),
                   ("Answer", ["verdict, findings", "and concrete fixes"])],
                  "Claude explains each blocking finding and the fix", "Claude says what a human should check"),
    "mcp": ("MCP clients",
            [("Add the server", ["diffverdict mcp in", "your client's config"]),
             ("Ask", ['"Is this branch', 'safe to merge?"']),
             ("Tool call", ["review_git or", "review_diff"]),
             ("Answer", ["verdict and findings", "in the chat"])],
            "the assistant shows the blocking findings", "the assistant says what to check"),
}


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "how-it-works.svg").write_text(how_it_works())
    (out / "verdicts.svg").write_text(verdicts())
    for key, (name, steps, rule, review) in FLOWS.items():
        (out / f"flow-{key}.svg").write_text(flow(name, steps, rule, review))
    print("\n".join(sorted(p.name for p in out.glob("*.svg"))))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
