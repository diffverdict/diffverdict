"""v6 security checks that need more than one line: CI workflows, CORS, IAM, Kubernetes RBAC,
iOS App Transport Security, Android exported components and Java XML parsers.

Kept apart from security.py so the per-line rule table stays readable. Each function returns
Finding objects built through the pillar's `finding()` helper.
"""
from __future__ import annotations

import re

from .. import context as ctx
from ..models import FileChange, Severity

JVM = {"java", "kotlin"}
TRUSTED_ACTION_OWNERS = {"actions", "github", "diffverdict"}      # ours: the version our own guides tell people to use

GHA_UNTRUSTED = re.compile(
    r"\$\{\{\s*(github\.event\.(issue\.(title|body)|pull_request\.(title|body|head\.ref|head\.label)|comment\.body|"
    r"review\.body|review_comment\.body|discussion\.(title|body)|head_commit\.(message|author\.(name|email))|"
    r"commits.*?\.(message|author)|workflow_run\.(head_branch|display_title|head_commit\.message))|github\.head_ref)")
GHA_PRIVILEGED = re.compile(r"\b(pull_request_target|issue_comment|issues|discussion|workflow_run)\b")

CORS_CREDS = re.compile(r"""Access-Control-Allow-Credentials['"]?\s*[:,]\s*['"]?true|credentials\s*:\s*true|"""
                        r"""(allow|supports)_credentials\s*=\s*True|AllowCredentials\(\)""")
CORS_ANY = re.compile(r"""origin\s*:\s*(true|['"]\*['"])|allow_origins\s*=\s*\[\s*['"]\*|AllowAnyOrigin\(\)|"""
                      r"""SetIsOriginAllowed\(\s*_?\s*=>\s*true|Allow-Origin['"]?\s*[:,]\s*(req\.headers\.origin|request\.headers)""")
IAM_ACTION_ANY = re.compile(r'("Action"|\bactions)\s*[:=]\s*\[?\s*"\*"')
IAM_RESOURCE_ANY = re.compile(r'("Resource"|\bresources)\s*[:=]\s*\[?\s*"\*"')
IAM_DENY = re.compile(r'"?[Ee]ffect"?\s*[:=]\s*"Deny"')
IAM_PRINCIPAL_ANY = re.compile(r'"Principal"\s*:\s*("\*"|\{\s*"AWS"\s*:\s*"\*")')
XML_FACTORY = re.compile(r"(DocumentBuilderFactory|SAXParserFactory|XMLInputFactory|TransformerFactory|SchemaFactory)"
                         r"\.newInstance\(\)")
XML_HARDENED = re.compile(r"disallow-doctype-decl|FEATURE_SECURE_PROCESSING|ACCESS_EXTERNAL_DTD|SUPPORT_DTD|"
                          r"setExpandEntityReferences\(\s*false")


def _script_lines(f: FileChange) -> dict[int, str]:
    """What the added lines hold inside run:/script: blocks, by line number. v7.10: unchanged lines open and close blocks
    too: an `env:` between two added lines had its values, the safe place for event data, read as shell."""
    out: dict[int, str] = {}
    for hunk in f.hunks:
        number, in_run, run_indent = 0, False, 0
        for row in hunk.rstrip("\n").split("\n"):
            row = row or " "            # some tools strip the space that stands for an unchanged empty line
            at = re.match(r"@@ -\S+ \+(\d+)", row)
            if at:
                number, in_run = int(at.group(1)), False
                continue
            if row[:1] not in ("+", " "):
                continue
            t = row[1:]
            ind = len(t) - len(t.lstrip())
            m = re.match(r"\s*(-\s*)?(run|script)\s*:\s*(.*)$", t)
            if m:
                in_run, run_indent, body = True, m.start(2), m.group(3)     # `- run:` and the `env:` below it share a column
            elif in_run and (not t.strip() or ind > run_indent):
                body = t
            else:
                in_run, body = False, ""
            if row[0] == "+":
                out[number] = body
            number += 1
    return out


def github_actions(pillar, f: FileChange, raw: list[str], text: str) -> list:
    """Script injection through ${{ github.event.* }} in run:/script: blocks; unpinned third-party actions."""
    out = []
    privileged = bool(GHA_PRIVILEGED.search(text))
    scripts = _script_lines(f)
    for idx, line in enumerate(f.added):
        t = raw[idx]
        if GHA_UNTRUSTED.search(scripts.get(line.number, t)):      # past a hunk's kept text: read as shell
            out.append(pillar.finding(
                "SEC-GHA-SCRIPT-INJECTION", Severity.CRITICAL if privileged else Severity.HIGH,
                "Untrusted event data interpolated into a workflow script (shell injection)",
                file=f.path, line=line.number, blocking=privileged, evidence=t.strip()[:160],
                suggestion='Pass the value through `env:` and reference it as "$VAR" in the script.'))
        u = re.match(r"\s*-?\s*uses:\s*([\w.\-]+)/[\w./\-]+@(\S+)", t)
        if u and u.group(1).lower() not in TRUSTED_ACTION_OWNERS and not re.fullmatch(r"[0-9a-f]{40}", u.group(2)):
            sensitive = privileged or re.search(r"secrets\.(?!GITHUB_TOKEN)|id-token\s*:\s*write", text)
            out.append(pillar.finding(
                "SEC-GHA-UNPINNED", Severity.HIGH if sensitive else Severity.MEDIUM,
                "Third-party action pinned to a mutable tag, not a commit SHA (supply-chain risk)",
                file=f.path, line=line.number, evidence=t.strip()[:160],
                suggestion="Pin to the full commit SHA (`uses: owner/action@<40-char sha>  # v1.2.3`)."))
    return out


def config_blocks(pillar, f: FileChange, raw: list[str], masked: list[str]) -> list:
    out = []
    lang = ctx.language(f.path)
    if ctx.is_docs(f.path) or ctx.is_test(f.path):
        return out
    text = "\n".join(masked)

    if CORS_CREDS.search(text) and CORS_ANY.search(text):
        out.append(pillar.finding("SEC-CORS-CREDS", Severity.HIGH,
                                  "CORS accepts any origin while allowing credentials (cross-site data theft)",
                                  file=f.path, suggestion="Use an explicit origin allow-list when credentials are on."))

    if lang in {"json", "terraform", "yaml"}:
        for m in IAM_ACTION_ANY.finditer(text):
            window = text[max(0, m.start() - 600): m.end() + 600]
            if IAM_RESOURCE_ANY.search(window) and not IAM_DENY.search(window):
                out.append(pillar.finding("SEC-IAM-WILDCARD", Severity.CRITICAL,
                                          "IAM policy allows every action on every resource (admin grant)",
                                          file=f.path, blocking=True,
                                          suggestion="Grant only the specific actions and resources needed."))
                break
        for m in IAM_PRINCIPAL_ANY.finditer(text):
            window = text[max(0, m.start() - 600): m.end() + 600]
            if '"Condition"' not in window and not IAM_DENY.search(window):
                out.append(pillar.finding("SEC-IAM-PUBLIC-PRINCIPAL", Severity.CRITICAL,
                                          "Resource policy grants access to any principal (public)",
                                          file=f.path, blocking=True,
                                          suggestion="Name the principals, or add a restrictive Condition."))
                break
        if re.search(r"verbs\s*:\s*\[?\s*['\"]?\*", text) and re.search(r"resources\s*:\s*\[?\s*['\"]?\*", text):
            out.append(pillar.finding("SEC-K8S-RBAC-WILDCARD", Severity.HIGH,
                                      "Kubernetes role grants all verbs on all resources", file=f.path,
                                      suggestion="List only the verbs and resources the workload needs."))

    if lang == "plist":
        for i, t in enumerate(raw):
            nxt = " ".join(raw[i + 1:i + 3])
            if "<key>NSAllowsArbitraryLoads</key>" in t and "<true/>" in nxt:
                out.append(pillar.finding("SEC-IOS-ATS", Severity.HIGH,
                                          "App Transport Security disabled (arbitrary HTTP loads allowed)",
                                          file=f.path, line=f.added[i].number,
                                          suggestion="Remove NSAllowsArbitraryLoads; add scoped exception domains."))
            elif re.search(r"<key>(NSAllowsArbitraryLoadsInWebContent|NSAllowsArbitraryLoadsForMedia|"
                           r"NSExceptionAllowsInsecureHTTPLoads)</key>", t) and "<true/>" in nxt:
                out.append(pillar.finding("SEC-IOS-ATS", Severity.MEDIUM, "Scoped App Transport Security exception",
                                          file=f.path, line=f.added[i].number,
                                          suggestion="Remove it once the host serves HTTPS; until then name only "
                                                     "that domain."))

    if f.path.endswith("AndroidManifest.xml"):
        for m in re.finditer(r"<(activity|service|receiver|provider)\b[^>]*>", text, re.S):
            el = m.group(0)
            if 'android:exported="true"' in el and "android:permission" not in el and \
                    "android.intent.category.LAUNCHER" not in text[m.end(): m.end() + 400]:
                sev = Severity.HIGH if m.group(1) in {"provider", "receiver"} else Severity.MEDIUM
                out.append(pillar.finding("SEC-ANDROID-EXPORTED", sev,
                                          f"Exported {m.group(1)} without a permission (callable by any app)",
                                          file=f.path, confidence="medium",
                                          suggestion="Set exported=false or require a signature permission."))

    if lang in JVM and XML_FACTORY.search(text) and not XML_HARDENED.search(text):
        out.append(pillar.finding("SEC-XXE", Severity.HIGH,
                                  "XML parser created without disabling external entities (possible XXE)",
                                  file=f.path, confidence="low",
                                  suggestion='setFeature("http://apache.org/xml/features/disallow-doctype-decl", true).'))
    return out
