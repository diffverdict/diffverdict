"""`diffverdict ci`: review the current pull/merge request from inside a CI system.

Supported CI systems, detected from the environment (or chosen with --platform):

    github     GitHub Actions, also Gitea and Forgejo Actions
    gitlab     GitLab CI
    bitbucket  Bitbucket Pipelines
    azure      Azure Pipelines (Azure Repos or GitHub repositories)
    jenkins    Jenkins multibranch pipelines (CHANGE_* variables)
    circleci   CircleCI

The CI system says which commits to diff. The *forge* (where the PR lives) is where the report goes:

* GitHub / Gitea / Forgejo: one PR comment kept up to date, job summary, inline annotations, step outputs;
* GitLab: one merge request note and a Code Quality report;
* Bitbucket Cloud: one PR comment and a Code Insights report with annotations on the diff
  (inside Pipelines the report needs no token);
* Azure Repos: one PR thread (resolved when the PR passes), inline issues, build summary, output variables;
* Jenkins / CircleCI: console report and files (`--junit`, `--sarif`, `--markdown`). When the PR URL
  points at GitHub, GitLab, Bitbucket or Gitea and a token for it is set, the comment goes there.

Posting is best effort: a missing or read-only token (fork PRs) only produces a warning.

Exit codes follow `--fail-on`:
    fail    (default) 1 on FAIL, 0 otherwise; REVIEW becomes a warning
    review  1 on FAIL, 2 on REVIEW (GitLab: `allow_failure: exit_codes: [2]` turns it orange)
    never   always 0
"""
from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping

from . import gitutil, lastrun
from .config import CONFIG_NAMES, committed_config, load_config
from .engine import ReviewEngine
from .models import Decision, ReviewReport
from .pillars.agent_eval import load_agent_eval
from .reporters import to_codequality, to_junit, to_markdown, to_sarif

MARKER = "<!-- diffverdict-report -->"
UA = "diffverdict-ci"
PLATFORMS = ("github", "gitlab", "bitbucket", "azure", "jenkins", "circleci")
BITBUCKET_API = "https://api.bitbucket.org/2.0"
BITBUCKET_PROXY_API = "http://api.bitbucket.org/2.0"   # Pipelines' auth proxy only takes plain http
TOKEN_VARS = {
    "github": ("DIFFVERDICT_GITHUB_TOKEN", "GITHUB_TOKEN"),
    "gitea": ("DIFFVERDICT_GITEA_TOKEN", "DIFFVERDICT_GITHUB_TOKEN", "GITEA_TOKEN", "GITHUB_TOKEN"),
    "gitlab": ("DIFFVERDICT_GITLAB_TOKEN", "GITLAB_TOKEN"),
    "bitbucket": ("DIFFVERDICT_BITBUCKET_TOKEN", "BITBUCKET_TOKEN"),
    "azure": ("DIFFVERDICT_AZURE_TOKEN", "SYSTEM_ACCESSTOKEN"),
}
FETCH_HINT = {
    "github": "actions/checkout with `fetch-depth: 0`",
    "gitlab": 'GIT_DEPTH: "0"',
    "bitbucket": "`clone: depth: full`, then `git fetch origin <target branch>`",
    "azure": "`checkout: self` with `fetchDepth: 0`",
    "jenkins": "a full clone, then `git fetch origin <target branch>`",
    "circleci": "a full checkout, then `git fetch origin <target branch>`",
}


@dataclass
class CIContext:
    platform: str          # CI system, one of PLATFORMS
    base: str
    head: str
    title: str
    description: str
    number: str
    project: str           # owner/repo (GitHub, Gitea, Bitbucket), id or path (GitLab), repository id (Azure)
    api_url: str
    token: str
    forge: str = ""        # where the PR lives: github | gitea | gitlab | bitbucket | azure ("" = unknown)
    base_branch: str = ""  # target branch; used when the base commit isn't known or isn't fetched
    user: str = ""         # Bitbucket: account email for an Atlassian API token (basic auth)
    author_association: str = ""   # GitHub: OWNER / MEMBER / CONTRIBUTOR / FIRST_TIME_CONTRIBUTOR ... (defect-risk model)
    earlier: tuple[Any, str] | None = None     # DiffVerdict's comment from an earlier run: how to find it, its text
    rules_from: str = ""   # commit whose branch holds the trusted settings, when that isn't `base` (GitHub stacks)
    author: str = ""       # the PR author's login, where the CI says (never asked to review their own PR)

    @property
    def pr_word(self) -> str:
        return "MR" if self.forge == "gitlab" or self.platform == "gitlab" else "PR"


class CIError(RuntimeError):
    pass


class NothingToReview(Exception):
    """The job runs for something that was reviewed before. The message says what."""


def _token(env: Mapping[str, str], forge: str) -> str:
    return next((env[v] for v in TOKEN_VARS.get(forge, ()) if env.get(v)), "")


# -- environment ------------------------------------------------------------------------------
def detect_platform(env: Mapping[str, str]) -> str | None:
    if env.get("GITHUB_ACTIONS") == "true":     # Gitea / Forgejo Actions set it too
        return "github"
    if env.get("GITLAB_CI") == "true":
        return "gitlab"
    if env.get("BITBUCKET_BUILD_NUMBER"):
        return "bitbucket"
    if env.get("TF_BUILD", "").lower() == "true":
        return "azure"
    if env.get("CIRCLECI") == "true":
        return "circleci"
    if env.get("JENKINS_URL") or env.get("JENKINS_HOME"):
        return "jenkins"
    return None


def forge_from_url(url: str) -> tuple[str, str, str, str] | None:
    """(forge, api_url, project, number) for a PR/MR web URL, or None if it isn't recognised."""
    u = urllib.parse.urlsplit(url or "")
    if u.scheme not in ("http", "https") or not u.netloc:
        return None
    host = f"{u.scheme}://{u.netloc}"
    parts = [p for p in u.path.split("/") if p]
    if "-" in parts:                                         # GitLab: /group/sub/proj/-/merge_requests/5
        i = parts.index("-")
        if len(parts) > i + 2 and parts[i + 1] == "merge_requests" and i > 0:
            return "gitlab", f"{host}/api/v4", "/".join(parts[:i]), parts[i + 2]
    if len(parts) >= 4 and parts[2] == "pull-requests" and u.netloc == "bitbucket.org":
        return "bitbucket", BITBUCKET_API, f"{parts[0]}/{parts[1]}", parts[3]
    if len(parts) >= 4 and parts[2] == "pull":               # GitHub / GitHub Enterprise Server
        api = "https://api.github.com" if u.netloc == "github.com" else f"{host}/api/v3"
        return "github", api, f"{parts[0]}/{parts[1]}", parts[3]
    if len(parts) >= 4 and parts[2] == "pulls":              # Gitea / Forgejo
        return "gitea", f"{host}/api/v1", f"{parts[0]}/{parts[1]}", parts[3]
    return None


def _attach_forge(ctx: CIContext, url: str, env: Mapping[str, str]) -> None:
    found = forge_from_url(url)
    if found:
        ctx.forge, ctx.api_url, ctx.project, number = found
        ctx.number = ctx.number or number
        ctx.token = _token(env, ctx.forge)
        if ctx.forge == "bitbucket":
            ctx.user = env.get("DIFFVERDICT_BITBUCKET_USER", "")


def github_context(env: Mapping[str, str]) -> CIContext:
    path = env.get("GITHUB_EVENT_PATH")
    if not path or not os.path.exists(path):
        raise CIError("GITHUB_EVENT_PATH is not set; run this inside GitHub Actions")
    with open(path, encoding="utf-8") as fh:
        event = json.load(fh)
    pr = event.get("pull_request")
    if not pr and event.get("merge_group"):
        raise NothingToReview("this is a merge queue, and each pull request in it was reviewed before it could enter. "
                              "Keep this check required on the branch, or that isn't so")
    if not pr:
        raise CIError(f"event '{env.get('GITHUB_EVENT_NAME', '?')}' has no pull_request; "
                      "trigger the workflow with `on: pull_request`")
    forge = "gitea" if "true" in (env.get("GITEA_ACTIONS"), env.get("FORGEJO_ACTIONS")) else "github"
    ctx = CIContext(
        platform="github", forge=forge, base=pr["base"]["sha"], head=pr["head"]["sha"],
        title=pr.get("title") or "", description=pr.get("body") or "", number=str(pr["number"]),
        project=env.get("GITHUB_REPOSITORY", ""), api_url=env.get("GITHUB_API_URL", "https://api.github.com"),
        token=_token(env, forge), base_branch=(pr.get("base") or {}).get("ref") or "",
        author_association=("BOT" if (pr.get("user") or {}).get("type") == "Bot" else pr.get("author_association") or ""),
        author=(pr.get("user") or {}).get("login") or "",
        # a pull request in a stack targets the one below it, which nobody has merged: its settings aren't trusted yet
        rules_from=((pr.get("stack") or {}).get("base") or {}).get("sha") or "",
    )
    load_pr_meta(ctx)   # a re-run replays the saved event, with the title and description of that time
    return ctx


def gitlab_context(env: Mapping[str, str]) -> CIContext:
    iid = env.get("CI_MERGE_REQUEST_IID")
    if not iid:
        raise CIError("CI_MERGE_REQUEST_IID is not set; run the job in a merge request pipeline "
                      "(rules: - if: $CI_PIPELINE_SOURCE == \"merge_request_event\")")
    ctx = CIContext(
        platform="gitlab", forge="gitlab", base=env.get("CI_MERGE_REQUEST_DIFF_BASE_SHA", ""),
        # a merged results pipeline runs on a trial merge, which holds other people's changes too; only there GitLab
        # sets the source branch's own commit
        head=env.get("CI_MERGE_REQUEST_SOURCE_BRANCH_SHA") or env.get("CI_COMMIT_SHA", "HEAD"),
        title=env.get("CI_MERGE_REQUEST_TITLE", ""),
        description=env.get("CI_MERGE_REQUEST_DESCRIPTION", ""), number=iid,
        # for a merge request from a fork the pipeline can run in the fork, which has its own number 4
        project=env.get("CI_MERGE_REQUEST_PROJECT_ID") or env.get("CI_PROJECT_ID", ""), api_url=env.get("CI_API_V4_URL", ""),
        token=_token(env, "gitlab"), base_branch=env.get("CI_MERGE_REQUEST_TARGET_BRANCH_NAME", ""),
        author=env.get("GITLAB_USER_LOGIN", ""),
    )
    if not ctx.base:
        raise CIError("CI_MERGE_REQUEST_DIFF_BASE_SHA is not set")
    load_pr_meta(ctx)   # CI_MERGE_REQUEST_DESCRIPTION can be truncated; the API has the full text
    return ctx


def bitbucket_context(env: Mapping[str, str]) -> CIContext:
    pr = env.get("BITBUCKET_PR_ID")
    if not pr:
        raise CIError("BITBUCKET_PR_ID is not set; run DiffVerdict from a `pull-requests:` pipeline")
    ctx = CIContext(
        platform="bitbucket", forge="bitbucket", base=env.get("BITBUCKET_PR_DESTINATION_COMMIT", ""),
        head=env.get("BITBUCKET_COMMIT") or "HEAD", title="", description="", number=pr,
        project=f"{env.get('BITBUCKET_WORKSPACE', '')}/{env.get('BITBUCKET_REPO_SLUG', '')}",
        api_url=env.get("DIFFVERDICT_BITBUCKET_API", BITBUCKET_API), token=_token(env, "bitbucket"),
        base_branch=env.get("BITBUCKET_PR_DESTINATION_BRANCH", ""), user=env.get("DIFFVERDICT_BITBUCKET_USER", ""),
    )
    load_pr_meta(ctx)
    return ctx


def azure_context(env: Mapping[str, str]) -> CIContext:
    pr = env.get("SYSTEM_PULLREQUEST_PULLREQUESTID")
    if not pr:
        raise CIError("SYSTEM_PULLREQUEST_PULLREQUESTID is not set; run DiffVerdict in a pull request build "
                      "(Azure Repos: a build validation branch policy; GitHub: a `pr:` trigger)")
    ctx = CIContext(
        # the PR's own head commit, not the merge commit Azure checks out (its message is "Merge pull request …")
        platform="azure", base="",
        head=env.get("SYSTEM_PULLREQUEST_SOURCECOMMITID") or env.get("BUILD_SOURCEVERSION") or "HEAD",
        title="", description="",
        number=pr, project="", api_url="", token="",
        base_branch=env.get("SYSTEM_PULLREQUEST_TARGETBRANCH", "").removeprefix("refs/heads/"),
    )
    provider = env.get("BUILD_REPOSITORY_PROVIDER", "")
    if provider == "TfsGit":
        collection = env.get("SYSTEM_COLLECTIONURI", "").rstrip("/")
        project = urllib.parse.quote(env.get("SYSTEM_TEAMPROJECT", ""), safe="")
        ctx.forge, ctx.project = "azure", env.get("BUILD_REPOSITORY_ID", "")
        ctx.api_url = f"{collection}/{project}/_apis/git/repositories/{ctx.project}"
        ctx.token = _token(env, "azure")
    elif provider in ("GitHub", "GitHubEnterprise"):
        ctx.number = env.get("SYSTEM_PULLREQUEST_PULLREQUESTNUMBER") or pr
        _attach_forge(ctx, f"{env.get('BUILD_REPOSITORY_URI', '').removesuffix('.git')}/pull/{ctx.number}", env)
    load_pr_meta(ctx)
    return ctx


def jenkins_context(env: Mapping[str, str]) -> CIContext:
    ctx = CIContext(
        platform="jenkins", base="", head=env.get("GIT_COMMIT") or "HEAD", title=env.get("CHANGE_TITLE", ""),
        description="", number=env.get("CHANGE_ID", ""), project="", api_url="", token="",
        base_branch=env.get("CHANGE_TARGET", ""),
    )
    _attach_forge(ctx, env.get("CHANGE_URL", ""), env)
    load_pr_meta(ctx)
    return ctx


def circleci_context(env: Mapping[str, str]) -> CIContext:
    ctx = CIContext(
        platform="circleci", base="", head=env.get("CIRCLE_SHA1") or "HEAD", title="", description="",
        number="", project="", api_url="", token="",
    )
    url = env.get("CIRCLE_PULL_REQUEST") or (env.get("CIRCLE_PULL_REQUESTS") or "").split(",")[0]
    _attach_forge(ctx, url.strip(), env)
    load_pr_meta(ctx)
    return ctx


CONTEXTS = {"github": github_context, "gitlab": gitlab_context, "bitbucket": bitbucket_context,
            "azure": azure_context, "jenkins": jenkins_context, "circleci": circleci_context}


# -- HTTP -------------------------------------------------------------------------------------
def _api(ctx: CIContext, method: str, path: str, body: Any = None, proxy: str = "") -> Any:
    """Call the forge's REST API. `proxy`: Bitbucket Pipelines' auth proxy (Code Insights without a token)."""
    root = BITBUCKET_PROXY_API if proxy else ctx.api_url.rstrip("/")
    url = path if path.startswith(root) else root + path
    if ctx.forge == "azure":
        url += ("&" if "?" in url else "?") + "api-version=7.1"
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if ctx.forge == "github":
        headers.update({"Authorization": f"Bearer {ctx.token}", "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28"})
    elif ctx.forge == "gitea":
        headers["Authorization"] = f"token {ctx.token}"
    elif ctx.forge == "gitlab":
        headers["PRIVATE-TOKEN"] = ctx.token
    elif ctx.forge == "bitbucket" and not proxy:
        if ctx.user:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{ctx.user}:{ctx.token}".encode()).decode()
        else:
            headers["Authorization"] = f"Bearer {ctx.token}"
    elif ctx.forge == "azure":
        headers["Authorization"] = f"Bearer {ctx.token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    opener = (urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
              if proxy else urllib.request.build_opener())
    shown = urllib.parse.urlsplit(url).path
    try:
        with opener.open(req, timeout=30) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise CIError(f"{method} {shown} -> HTTP {e.code}") from e
    except urllib.error.URLError as e:
        raise CIError(f"{method} {shown} -> {e.reason}") from e
    except (OSError, http.client.HTTPException) as e:       # a dropped connection or a timeout while reading
        raise CIError(f"{method} {shown} -> {e or type(e).__name__}") from e
    try:
        return json.loads(raw) if raw else None
    except ValueError as e:
        raise CIError(f"{method} {shown} -> the answer is not JSON") from e


def _gl_project(ctx: CIContext) -> str:
    return urllib.parse.quote(ctx.project, safe="")


def load_pr_meta(ctx: CIContext) -> None:
    """Fill title, description and base from the forge's API (best effort, needs a token)."""
    if not (ctx.token and ctx.api_url and ctx.forge and ctx.number):
        return
    try:
        if ctx.forge in ("github", "gitea"):
            pr = _api(ctx, "GET", f"/repos/{ctx.project}/pulls/{ctx.number}") or {}
            title, desc = pr.get("title"), pr.get("body")
            base_sha, branch = (pr.get("base") or {}).get("sha"), (pr.get("base") or {}).get("ref")
        elif ctx.forge == "gitlab":
            pr = _api(ctx, "GET", f"/projects/{_gl_project(ctx)}/merge_requests/{ctx.number}") or {}
            title, desc = pr.get("title"), pr.get("description")
            base_sha, branch = (pr.get("diff_refs") or {}).get("base_sha"), pr.get("target_branch")
            ctx.author = (pr.get("author") or {}).get("username") or ctx.author      # not who started the pipeline
        elif ctx.forge == "bitbucket":
            pr = _api(ctx, "GET", f"/repositories/{ctx.project}/pullrequests/{ctx.number}") or {}
            title, desc = pr.get("title"), pr.get("description")
            dest = pr.get("destination") or {}
            base_sha, branch = (dest.get("commit") or {}).get("hash"), (dest.get("branch") or {}).get("name")
        else:  # azure
            pr = _api(ctx, "GET", f"/pullRequests/{ctx.number}") or {}
            title, desc = pr.get("title"), pr.get("description")
            base_sha = (pr.get("lastMergeTargetCommit") or {}).get("commitId")
            branch = (pr.get("targetRefName") or "").removeprefix("refs/heads/")
    except CIError as e:
        _warn(ctx.platform, f"could not read the {ctx.pr_word} from the API: {e}")
        return
    ctx.title = title or ctx.title
    if title:                       # a real answer: an empty description there is empty now, whatever the event said
        ctx.description = desc or ""
    ctx.base = ctx.base or base_sha or ""
    ctx.base_branch = ctx.base_branch or branch or ""


def resolve_base(ctx: CIContext, repo: str) -> str:
    """The base commit to diff against: the known base SHA if it's in the clone, else origin/<target>."""
    candidates = [ctx.base] if ctx.base else []
    if ctx.base_branch:
        candidates += [f"origin/{ctx.base_branch}", ctx.base_branch]
    for rev in candidates:
        try:
            if gitutil.rev_exists(rev, repo):
                return rev
        except gitutil.GitError:
            continue
    if not candidates and ctx.number:
        raise CIError(f"found {ctx.pr_word} {ctx.number}, but {ctx.platform} doesn't say which branch it "
                      "targets; pass --base-branch (e.g. --base-branch main), or give the job a token for the forge so "
                      "it can look it up")
    if not candidates:
        raise CIError(f"no pull request found in the {ctx.platform} environment; pass --base "
                      "(e.g. --base origin/main) to review against a branch")
    raise CIError(f"commit {candidates[0]} is not in the clone; fetch full history ({FETCH_HINT[ctx.platform]})")


# -- PR comment -------------------------------------------------------------------------------
def _comments_path(ctx: CIContext) -> str:
    if ctx.forge in ("github", "gitea"):
        return f"/repos/{ctx.project}/issues/{ctx.number}/comments"
    if ctx.forge == "gitlab":
        return f"/projects/{_gl_project(ctx)}/merge_requests/{ctx.number}/notes"
    if ctx.forge == "bitbucket":
        return f"/repositories/{ctx.project}/pullrequests/{ctx.number}/comments"
    raise CIError(f"comments are not supported for forge {ctx.forge!r}")


def _find_comment(ctx: CIContext, base: str) -> tuple[Any, str] | None:
    """(id, text) of the comment from an earlier run."""
    if ctx.forge == "bitbucket":
        url = f"{base}?pagelen=100"
        for _ in range(20):
            page = _api(ctx, "GET", url) or {}
            for c in page.get("values") or []:
                if MARKER in ((c.get("content") or {}).get("raw") or "") and not c.get("deleted"):
                    return c["id"], c["content"]["raw"]
            url = page.get("next") or ""
            if not url.startswith(ctx.api_url.rstrip("/")):
                return None
        return None
    size, param = (50, "limit") if ctx.forge == "gitea" else (100, "per_page")
    for page in range(1, 11):
        items = _api(ctx, "GET", f"{base}?{param}={size}&page={page}") or []
        hit = next((c for c in items if MARKER in (c.get("body") or "")), None)
        if hit:
            return hit["id"], hit["body"]
        if len(items) < size:
            break
    return None


def _find_azure_thread(ctx: CIContext) -> tuple[Any, str] | None:
    threads = (_api(ctx, "GET", f"/pullRequests/{ctx.number}/threads") or {}).get("value") or []
    for t in threads:
        comments = t.get("comments") or []
        if comments and MARKER in (comments[0].get("content") or "") and not t.get("isDeleted"):
            return (t["id"], comments[0]["id"]), comments[0]["content"]
    return None


def earlier_comment(ctx: CIContext) -> str:
    """The text of DiffVerdict's comment from an earlier run, or "". Looked up once per run."""
    if ctx.earlier is None:
        ctx.earlier = (_find_azure_thread(ctx) if ctx.forge == "azure" else _find_comment(ctx, _comments_path(ctx))) \
            or (None, "")
    return ctx.earlier[1]


def _upsert_azure_thread(ctx: CIContext, body: str, resolved: bool) -> str:
    status = 2 if resolved else 1    # 1 = active, 2 = fixed (resolved)
    if ctx.earlier[0]:
        thread, comment = ctx.earlier[0]
        base = f"/pullRequests/{ctx.number}/threads/{thread}"
        _api(ctx, "PATCH", f"{base}/comments/{comment}", {"content": body})
        _api(ctx, "PATCH", base, {"status": status})
        return "updated"
    _api(ctx, "POST", f"/pullRequests/{ctx.number}/threads",
         {"comments": [{"parentCommentId": 0, "content": body, "commentType": 1}], "status": status})
    return "created"


def upsert_comment(ctx: CIContext, body: str, resolved: bool = False) -> str:
    """Create the DiffVerdict comment, or edit the one from an earlier run. Returns 'created'/'updated'."""
    body = f"{MARKER}\n{body}"
    earlier_comment(ctx)
    if ctx.forge == "azure":
        return _upsert_azure_thread(ctx, body, resolved)
    base = _comments_path(ctx)
    payload = {"content": {"raw": body}} if ctx.forge == "bitbucket" else {"body": body}
    existing = ctx.earlier[0]
    if existing is None:
        _api(ctx, "POST", base, payload)
        return "created"
    if ctx.forge in ("github", "gitea"):
        _api(ctx, "PATCH", f"/repos/{ctx.project}/issues/comments/{existing}", payload)
    else:
        _api(ctx, "PUT", f"{base}/{existing}", payload)
    return "updated"


# -- Bitbucket Code Insights ------------------------------------------------------------------
BB_SEVERITY = {"critical": "CRITICAL", "high": "HIGH", "medium": "MEDIUM", "low": "LOW", "info": "LOW"}


def bitbucket_annotations(report: ReviewReport, limit: int = 1000) -> list[dict]:
    out = []
    for i, f in enumerate(sorted((f for f in report.findings if f.file), key=lambda f: -f.severity.rank)[:limit]):
        a = {"external_id": f"diffverdict-{i + 1}", "summary": f"{f.rule}: {f.message}"[:450],
             "annotation_type": ("VULNERABILITY" if f.pillar == "security"
                                 else "BUG" if f.pillar in ("risk", "testing") else "CODE_SMELL"),
             "severity": "LOW" if f.mode != "enforce" else BB_SEVERITY[f.severity.value], "path": f.file}
        if f.line:
            a["line"] = f.line
        details = " ".join(x for x in ((" (blocking)" if f.blocking else ""), f.suggestion or "") if x).strip()
        if details:
            a["details"] = details[:2000]
        out.append(a)
    return out


def bitbucket_insights(ctx: CIContext, report: ReviewReport, fail_on: str, env: Mapping[str, str]) -> None:
    """Publish a Code Insights report on the head commit, with one annotation per located finding."""
    proxy = "" if ctx.token else env.get("DIFFVERDICT_BITBUCKET_PROXY", "http://localhost:29418")
    path = f"/repositories/{ctx.project}/commit/{ctx.head}/reports/diffverdict"
    failed = report.stats.get("mode") != "observe" and (
        report.decision == Decision.FAIL or (report.decision == Decision.REVIEW and fail_on == "review"))
    d = report.decision.value
    try:
        _api(ctx, "DELETE", path, proxy=proxy)   # drops the annotations of an earlier run
    except CIError:
        pass
    _api(ctx, "PUT", path, {
        "title": "DiffVerdict", "reporter": "DiffVerdict", "report_type": "SECURITY",
        "result": "FAILED" if failed else "PASSED",
        "details": f"{d.upper()} ({report.score:.1f}/100, risk {report.risk_level}). {' '.join(report.reasons)}"[:2000],
        "data": [
            {"title": "Decision", "type": "TEXT", "value": d.upper()},
            {"title": "Score", "type": "NUMBER", "value": round(report.score, 1)},
            {"title": "Risk", "type": "TEXT", "value": report.risk_level},
            {"title": "Findings", "type": "NUMBER", "value": len(report.findings)},
        ],
    }, proxy=proxy)
    anns = bitbucket_annotations(report)
    for i in range(0, len(anns), 100):
        _api(ctx, "POST", f"{path}/annotations", anns[i:i + 100], proxy=proxy)


# -- actions: approve, request reviewers, label (planned by actions.py) ----------------------------
APPROVE_MARKER = "<!-- diffverdict-approval -->"
ACTION_FORGES = {"approve": ("github", "gitea", "gitlab", "bitbucket"),
                 "reviewers": ("github", "gitea", "gitlab"),
                 "labels": ("github", "gitlab")}


def _approval_body(reason: str) -> str:
    return (f"{APPROVE_MARKER}\nDiffVerdict approved this pull request automatically: {reason}. "
            "The approval is withdrawn if a later push stops qualifying (`[actions] approve`).")


def _gh_own_approvals(ctx: CIContext) -> list[dict]:
    path = f"/repos/{ctx.project}/pulls/{ctx.number}/reviews"
    size, param = (50, "limit") if ctx.forge == "gitea" else (100, "per_page")
    out: list[dict] = []
    for page in range(1, 6):
        items = _api(ctx, "GET", f"{path}?{param}={size}&page={page}") or []
        out += [r for r in items if APPROVE_MARKER in (r.get("body") or "")
                and str(r.get("state") or "").upper() in ("APPROVED", "APPROVE")
                and not r.get("dismissed")]
        if len(items) < size:
            break
    return out


def set_approval(ctx: CIContext, approve: bool, reason: str) -> str:
    """Approve the PR, or withdraw DiffVerdict's own earlier approval. Returns what happened."""
    if ctx.forge in ("github", "gitea"):
        mine = _gh_own_approvals(ctx)
        if approve:
            if any(r.get("commit_id") == ctx.head for r in mine):
                return "already approved"
            event = "APPROVED" if ctx.forge == "gitea" else "APPROVE"
            _api(ctx, "POST", f"/repos/{ctx.project}/pulls/{ctx.number}/reviews",
                 {"event": event, "body": _approval_body(reason), "commit_id": ctx.head})
            return "approved"
        for r in mine:
            path = f"/repos/{ctx.project}/pulls/{ctx.number}/reviews/{r['id']}/dismissals"
            msg = f"DiffVerdict withdrew its approval: {reason}."
            if ctx.forge == "gitea":
                _api(ctx, "POST", path, {"message": msg})
            else:
                _api(ctx, "PUT", path, {"message": msg, "event": "DISMISS"})
        return "approval withdrawn" if mine else "nothing to withdraw"
    if ctx.forge == "gitlab":
        mr = f"/projects/{_gl_project(ctx)}/merge_requests/{ctx.number}"
        me = (_api(ctx, "GET", "/user") or {}).get("id")
        approvals = _api(ctx, "GET", f"{mr}/approvals") or {}
        mine = any((a.get("user") or {}).get("id") == me for a in approvals.get("approved_by") or [])
        if approve:
            if mine:
                return "already approved"
            _api(ctx, "POST", f"{mr}/approve", {"sha": ctx.head})
            return "approved"
        if mine:
            _api(ctx, "POST", f"{mr}/unapprove", {})
            return "approval withdrawn"
        return "nothing to withdraw"
    if ctx.forge == "bitbucket":
        path = f"/repositories/{ctx.project}/pullrequests/{ctx.number}/approve"
        try:
            _api(ctx, "POST" if approve else "DELETE", path)
        except CIError as e:      # 409: already approved; 404: nothing to withdraw
            if "HTTP 409" in str(e) or "HTTP 404" in str(e):
                return "already approved" if approve else "nothing to withdraw"
            raise
        return "approved" if approve else "approval withdrawn"
    raise CIError(f"approvals are not supported on {ctx.forge or 'this forge'}")


def request_reviewers(ctx: CIContext, owners: list[str]) -> str:
    from .actions import split_owners
    if ctx.forge in ("github", "gitea"):
        users, teams = split_owners(owners)
        users = [u for u in users if u.lower() != ctx.author.lower()]
        if not users and not teams:
            return "no one to ask"
        _api(ctx, "POST", f"/repos/{ctx.project}/pulls/{ctx.number}/requested_reviewers",
             {"reviewers": users, "team_reviewers": teams})
        return "requested " + ", ".join(owners)
    if ctx.forge == "gitlab":
        mr_path = f"/projects/{_gl_project(ctx)}/merge_requests/{ctx.number}"
        mr = _api(ctx, "GET", mr_path) or {}
        ids = [r["id"] for r in mr.get("reviewers") or [] if "id" in r]
        added = []
        for name in split_owners(owners)[0]:          # GitLab reviewers are users; groups are skipped
            hits = _api(ctx, "GET", f"/users?username={urllib.parse.quote(name, safe='')}") or []
            if hits and hits[0].get("id") not in ids and name.lower() != ctx.author.lower():
                ids.append(hits[0]["id"])
                added.append("@" + name)
        if not added:
            return "no one new to ask"
        _api(ctx, "PUT", mr_path, {"reviewer_ids": ids})
        return "requested " + ", ".join(added)
    raise CIError(f"reviewer requests are not supported on {ctx.forge or 'this forge'}")


def sync_labels(ctx: CIContext, wanted: list[str]) -> str:
    """Make the PR's diffverdict/* labels exactly `wanted`; other labels are left alone."""
    from .actions import LABEL_PREFIX
    if ctx.forge == "github":
        base = f"/repos/{ctx.project}/issues/{ctx.number}/labels"
        have = {lb.get("name", "") for lb in _api(ctx, "GET", f"{base}?per_page=100") or []}
        for name in sorted(n for n in have if n.startswith(LABEL_PREFIX) and n not in wanted):
            _api(ctx, "DELETE", f"{base}/{urllib.parse.quote(name, safe='')}")
        add = [n for n in wanted if n not in have]
        if add:
            _api(ctx, "POST", base, {"labels": add})
        return "labels " + ", ".join(wanted)
    if ctx.forge == "gitlab":
        mr_path = f"/projects/{_gl_project(ctx)}/merge_requests/{ctx.number}"
        have = set((_api(ctx, "GET", mr_path) or {}).get("labels") or [])
        stale = sorted(n for n in have if n.startswith(LABEL_PREFIX) and n not in wanted)
        add = [n for n in wanted if n not in have]
        if add or stale:
            _api(ctx, "PUT", mr_path, {"add_labels": ",".join(add), "remove_labels": ",".join(stale)})
        return "labels " + ", ".join(wanted)
    raise CIError(f"labels are not supported on {ctx.forge or 'this forge'}")


def read_codeowners(repo: str, rev: str) -> str:
    """The CODEOWNERS file as it is on the base branch (the PR's copy is part of the change under review)."""
    from .actions import CODEOWNERS_PATHS
    for name in CODEOWNERS_PATHS:
        spec = gitutil._check_rev(f"{rev}:{name}")
        if gitutil.run_git(["cat-file", "-t", spec], repo, check=False).strip() == "blob":
            return gitutil.run_git(["show", spec], repo)
    return ""


def run_actions(ctx: CIContext, report: ReviewReport, diff: str, cfg: dict[str, Any], repo: str,
                rev: str) -> None:
    from . import actions
    from .diff_parser import parse_diff
    acfg = cfg.get("actions") or {}
    if not any(acfg.get(k) for k in ("approve", "request_reviewers", "labels")):
        return
    files = sorted({p for f in parse_diff(diff) for p in (f.path, f.old_path) if p})
    try:
        owners_text = read_codeowners(repo, rev) if acfg.get("request_reviewers") and acfg.get("codeowners", True) else ""
    except gitutil.GitError:
        owners_text = ""
    prov = report.stats.get("provenance") or {}
    p = actions.plan(report, files, acfg, codeowners=owners_text, author_association=ctx.author_association,
                     author=ctx.author, ai_assisted=bool(prov.get("ai_assisted")),
                     observe=report.stats.get("mode") == "observe")
    for note in p.notes:
        print(f"DiffVerdict actions: {note}")
    if p.empty:
        return
    if not ctx.forge or not ctx.number:
        _warn(ctx.platform, "actions are configured but the pull request's forge is unknown; skipping them")
        return
    if not ctx.token:
        _warn(ctx.platform, f"actions are configured but there is no API token for {ctx.forge}; skipping them")
        return
    steps: list[tuple[str, Any]] = []
    if p.labels is not None:
        steps.append(("labels", lambda: sync_labels(ctx, p.labels or [])))
    if p.approve is not None:
        steps.append(("approve", lambda: set_approval(ctx, bool(p.approve), p.approve_reason)))
    if p.reviewers:
        steps.append(("reviewers", lambda: request_reviewers(ctx, p.reviewers)))
    for kind, step in steps:
        if ctx.forge not in ACTION_FORGES[kind]:
            _warn(ctx.platform, f"{kind} is not supported on {ctx.forge}; supported: {', '.join(ACTION_FORGES[kind])}")
            continue
        try:
            print(f"DiffVerdict actions: {step()}")
        except CIError as e:   # an action never changes the gate's exit code
            hint = (" (GitHub Actions: allow 'Actions to create and approve pull requests' in the repository "
                    "settings, and grant `pull-requests: write`)") if kind == "approve" and ctx.forge == "github" else ""
            _warn(ctx.platform, f"could not {kind.replace('approve', 'update the approval')} ({e}){hint}")


# -- output helpers ---------------------------------------------------------------------------
def _gh_escape(s: str, prop: bool = False) -> str:
    s = s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return s.replace(":", "%3A").replace(",", "%2C") if prop else s


def _azp_escape(s: str, prop: bool = False) -> str:
    s = s.replace("%", "%AZP25").replace("\r", "%0D").replace("\n", "%0A")
    return s.replace(";", "%3B").replace("]", "%5D") if prop else s


def _warn(platform: str, msg: str) -> None:
    if platform == "github":
        print(f"::warning title=DiffVerdict::{_gh_escape(msg)}")
    elif platform == "azure":
        print(f"##vso[task.logissue type=warning]DiffVerdict: {_azp_escape(msg)}")
    else:
        print(f"WARNING: {msg}", file=sys.stderr)


def github_annotations(report: ReviewReport, limit: int = 50) -> list[str]:
    level = {"critical": "error", "high": "error", "medium": "warning", "low": "notice", "info": "notice"}
    out = []
    for f in sorted(report.findings, key=lambda f: -f.severity.rank)[:limit]:
        props = [f"title={_gh_escape(f'DiffVerdict {f.rule}', True)}"]
        if f.file:
            props.insert(0, f"file={_gh_escape(f.file, True)}")
            if f.line:
                props.insert(1, f"line={f.line}")
        adv = f.mode != "enforce"
        msg = f.message + (" (advisory)" if adv else " (blocking)" if f.blocking else "") + \
            (f"\n{f.suggestion}" if f.suggestion else "")
        out.append(f"::{'notice' if adv else level[f.severity.value]} {','.join(props)}::{_gh_escape(msg)}")
    return out


def azure_issues(report: ReviewReport, limit: int = 50) -> list[str]:
    """`##vso[task.logissue]` lines; they show on the build summary and link to the file and line."""
    out = []
    for f in sorted(report.findings, key=lambda f: -f.severity.rank)[:limit]:
        if f.severity.value in ("low", "info") or f.mode != "enforce":
            continue
        props = ["type=" + ("error" if f.severity.value in ("critical", "high") else "warning")]
        if f.file:
            props.append(f"sourcepath={_azp_escape(f.file, True)}")
            if f.line:
                props.append(f"linenumber={f.line}")
        props.append(f"code={_azp_escape(f.rule, True)}")
        msg = f"DiffVerdict {f.rule}: {f.message}" + (" (blocking)" if f.blocking else "")
        out.append(f"##vso[task.logissue {';'.join(props)}]{_azp_escape(msg)}")
    return out


def _append(path: str | None, text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)


def _write(path: str | None, text: str) -> None:
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)


def exit_code(decision: Decision, fail_on: str) -> int:
    if fail_on == "never":
        return 0
    if decision == Decision.FAIL:
        return 1
    if decision == Decision.REVIEW and fail_on == "review":
        return 2
    return 0


# -- entry point ------------------------------------------------------------------------------
def run(a: argparse.Namespace, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    platform = detect_platform(env) if a.platform == "auto" else a.platform
    if platform not in PLATFORMS:
        print("diffverdict ci: no supported CI environment detected (GitHub Actions, GitLab CI, Bitbucket "
              "Pipelines, Azure Pipelines, Jenkins, CircleCI). Use `diffverdict review` locally, or pass "
              "--platform.", file=sys.stderr)
        return 3
    repo = a.repo or "."
    try:
        try:
            ctx = CONTEXTS[platform](env)
        except NothingToReview as e:
            print(f"DiffVerdict: nothing to review: {e}.")
            return 0
        if a.base:
            ctx.base, ctx.base_branch = a.base, ""
        elif a.base_branch and not ctx.base_branch:
            ctx.base_branch = a.base_branch
        if a.head:
            ctx.head = a.head
        if not gitutil.rev_exists(ctx.head, repo):
            raise CIError(f"commit {ctx.head} is not in the clone; fetch full history ({FETCH_HINT[platform]})")
        base = resolve_base(ctx, repo)
        diff = gitutil.diff_range(f"{base}...{ctx.head}", repo)
        merge_base = gitutil.run_git(["merge-base", "--end-of-options", base, ctx.head], repo, check=False).strip()
        trusted = merge_base or base
        if ctx.rules_from and not a.base:
            if not gitutil.rev_exists(ctx.rules_from, repo):
                raise CIError(f"commit {ctx.rules_from}, which this stack is built on, is not in the clone; fetch full "
                              f"history ({FETCH_HINT[platform]})")
            trusted = gitutil.merge_base(ctx.rules_from, repo, ctx.head)
        if not ctx.title:
            ctx.title, ctx.description = gitutil.last_commit_message(ctx.head, repo)
    except (CIError, gitutil.GitError) as e:
        print(f"diffverdict ci: {e}", file=sys.stderr)
        print("diffverdict ci: run `diffverdict doctor` in this job for a full setup check", file=sys.stderr)
        return 3

    try:
        cfg, source = ci_config(repo, trusted, a.config, getattr(a, "config_from_head", False))
    except (ValueError, OSError, gitutil.GitError) as e:
        print(f"diffverdict ci: can't read the configuration: {e}", file=sys.stderr)
        return 3
    changed = config_changes(diff, a.config)
    if changed and source != "head" and source != a.config:
        _warn(platform, f"this {ctx.pr_word} changes {', '.join(changed)}; the gate uses the version on the base "
                        f"branch ({source}), and the change takes effect once it is merged")
    extras = load_agent_eval(cfg, repo, a.agent_eval, a.agent_baseline)
    if getattr(a, "llm", False):
        cfg.setdefault("pillars", {}).setdefault("llm_review", {})["enabled"] = True
    if getattr(a, "osv", False):
        cfg.setdefault("pillars", {}).setdefault("security", {})["osv"] = True
    if getattr(a, "import_sarif", None):
        from .diff_parser import parse_diff
        from .sarif_in import load_sarif, read_sarif_files
        extras = dict(extras or {})
        extras["external_findings"] = load_sarif(read_sarif_files(a.import_sarif), parse_diff(diff))
    if getattr(a, "coverage", None):
        from . import coverage_in
        from .diff_parser import parse_diff
        top = gitutil.toplevel(repo)
        # GitHub checks out a trial merge by default: where that differs from the reviewed commit, lines don't fit
        found = coverage_in.load(a.coverage, parse_diff(diff), top, gitutil.tracked_files(repo),
                                 gitutil.differs(ctx.head, top))
        for note in found["notes"]:
            _warn(platform, f"coverage: {note}")
        for made in found["made"]:
            print(f"DiffVerdict: coverage: {made}")
        extras = {**(extras or {}), "coverage": found}
    extras = dict(extras or {})
    from .history import for_diff
    hist = for_diff(repo, diff, merge_base or base, ctx.head)      # defect-risk history features (jit.py)
    if hist:
        extras["history"] = hist
    if ctx.author_association:
        extras["author_association"] = ctx.author_association
    try:                                                  # AI provenance (provenance.py): declared, never gating
        extras["commit_messages"] = gitutil.commit_messages(merge_base or base, ctx.head, repo)
        extras["ai_notes"] = gitutil.ai_notes(merge_base or base, ctx.head, repo)
    except gitutil.GitError:
        pass
    if os.environ.get("DIFFVERDICT_SERVER"):
        report = _remote_review(ctx, diff, extras)
        if report is None:
            return 3
    else:
        # the change's own `diffverdict: ignore` comments count only if the base branch says so (decision 0016)
        own_ignores = source != "head" and (cfg.get("gates") or {}).get("inline_ignores") is True
        from . import related                             # code around the change, for the LLM reviewer only
        extras["checkout"] = lambda: related.checkout(repo, merge_base or base, ctx.head, cfg)
        engine = ReviewEngine(cfg, inline_ignores=own_ignores)
        report = engine.review_diff(diff, title=ctx.title, description=ctx.description, author=ctx.author,
                                    extras=extras)
    md = to_markdown(report)
    d = report.decision.value
    code = exit_code(report.decision, "never" if report.stats.get("mode") == "observe" else a.fail_on)

    where = f"{ctx.pr_word} #{ctx.number}" if ctx.number else f"{base}...{ctx.head[:12]}"
    print(f"DiffVerdict: {d.upper()} ({report.score:.1f}/100, risk {report.risk_level}) on {platform} {where}")
    for reason in report.reasons:
        print(f"  {reason}")

    _write(a.markdown, md)
    _write(a.sarif, to_sarif(report))
    _write(a.junit, to_junit(report))
    if platform == "gitlab" or a.codequality:
        _write(a.codequality or "gl-code-quality-report.json", to_codequality(report))

    if platform == "github":
        if a.annotations:
            for line in github_annotations(report):
                print(line)
        _append(env.get("GITHUB_STEP_SUMMARY"), md + "\n")
        _append(env.get("GITHUB_OUTPUT"), f"decision={d}\nscore={report.score:.1f}\n")
        if report.decision == Decision.REVIEW and a.fail_on == "fail":
            _warn(platform, "DiffVerdict asks for a human review before merging: " + "; ".join(report.reasons)[:500])
    elif platform == "azure":
        if a.annotations:
            for line in azure_issues(report):
                print(line)
        summary = a.markdown or os.path.join(env.get("AGENT_TEMPDIRECTORY") or tempfile.gettempdir(),
                                             "diffverdict.md")
        _write(summary, md)
        print(f"##vso[task.uploadsummary]{os.path.abspath(summary)}")
        print(f"##vso[task.setvariable variable=decision;isOutput=true]{d}")
        print(f"##vso[task.setvariable variable=score;isOutput=true]{report.score:.1f}")
        if code == 0 and report.decision != Decision.PASS:
            print("##vso[task.complete result=SucceededWithIssues;]DiffVerdict: " + d.upper())

    if platform == "bitbucket" and a.insights:
        try:
            bitbucket_insights(ctx, report, a.fail_on, env)
            print("DiffVerdict: Code Insights report published")
        except CIError as e:
            _warn(platform, f"could not publish the Code Insights report ({e})")

    if a.comment:
        if not ctx.forge:
            if platform in ("jenkins", "circleci", "azure") and ctx.number:
                _warn(platform, f"don't know where {ctx.pr_word} #{ctx.number} lives; skipping the comment")
        elif not ctx.token:
            var = TOKEN_VARS.get(ctx.forge, ("a token",))[0]
            hint = "github-token input" if platform == "github" else f"{var} variable"
            _warn(platform, f"no API token ({hint}); skipping the {ctx.pr_word} comment")
        else:
            try:
                settings = lastrun.config_id(cfg)
                since = lastrun.since_push(earlier_comment(ctx), report, diff, settings, ctx.head)
                quiet = report.decision == Decision.PASS and (cfg.get("actions") or {}).get("comment_on") == "problems"
                md = f"DiffVerdict: **PASS** ({report.score:.1f}/100). {since}".rstrip() if quiet else to_markdown(report, since=since)
                if ctx.forge != "bitbucket":          # Bitbucket prints HTML comments instead of hiding them
                    md += "\n\n" + lastrun.pack_state(report, diff, settings, ctx.head)
                if quiet and not earlier_comment(ctx):
                    print("DiffVerdict: no comment, because the change passes (comment_on = \"problems\")")
                else:
                    print(f"DiffVerdict: comment {upsert_comment(ctx, md, resolved=report.decision == Decision.PASS)}")
            except CIError as e:
                _warn(platform, f"could not post the report comment ({e}). On fork PRs the token is read-only; "
                                "the report is still in the job summary/artifacts.")

    acfg = cfg.setdefault("actions", {})
    for flag in ("approve", "request_reviewers", "labels"):
        if getattr(a, flag, False):
            acfg[flag] = True
    run_actions(ctx, report, diff, cfg, repo, trusted)
    return code


def _pr_url(ctx: CIContext, env: Mapping[str, str] | None = None) -> str:
    """The PR's web URL. A review sent to a server is linked to its PR by it, so every forge needs one."""
    env = os.environ if env is None else env
    given = {"jenkins": env.get("CHANGE_URL"), "circleci": env.get("CIRCLE_PULL_REQUEST")
             or (env.get("CIRCLE_PULL_REQUESTS") or "").split(",")[0].strip()}.get(ctx.platform)
    if given:
        return given
    if not ctx.number or not ctx.project:
        return ""
    if ctx.platform == "github":                  # GitHub, GitHub Enterprise Server, Gitea and Forgejo Actions
        host = (env.get("GITHUB_SERVER_URL") or ("" if ctx.forge == "gitea" else "https://github.com")).rstrip("/")
        return f"{host}/{ctx.project}/{'pulls' if ctx.forge == 'gitea' else 'pull'}/{ctx.number}" if host else ""
    if ctx.platform == "gitlab":
        home = (env.get("CI_MERGE_REQUEST_PROJECT_URL") or env.get("CI_PROJECT_URL") or "").rstrip("/")
        return f"{home}/-/merge_requests/{ctx.number}" if home else ""
    if ctx.forge == "azure":
        repo = env.get("BUILD_REPOSITORY_URI") or ""
        repo = re.sub(r"^(https?://)[^/@]*@", r"\1", repo).rstrip("/")      # Azure puts the org as a user name there
        return f"{repo}/pullrequest/{ctx.number}" if repo.startswith("http") else ""
    if ctx.forge == "github":
        return f"https://github.com/{ctx.project}/pull/{ctx.number}"
    if ctx.forge == "bitbucket":
        return f"https://bitbucket.org/{ctx.project}/pull-requests/{ctx.number}"
    return ""


def _remote_review(ctx: CIContext, diff: str, extras: dict):
    """DIFFVERDICT_SERVER is set: let the hosted platform judge the diff with the project's central policy,
    and record it on the dashboard. Comments, annotations and exit codes work as for a local review."""
    from .client import ClientError, DiffVerdictClient
    from .models import report_from_dict
    body: dict = {"source": ctx.platform, "commit": ctx.head, "pr_url": _pr_url(ctx), "author": ctx.author,
                  "commit_messages": extras.get("commit_messages") or None,
                  "branch": os.environ.get("GITHUB_HEAD_REF") or os.environ.get("CI_MERGE_REQUEST_SOURCE_BRANCH_NAME")
                  or os.environ.get("BITBUCKET_BRANCH") or os.environ.get("CHANGE_BRANCH")
                  or os.environ.get("CIRCLE_BRANCH")
                  or os.environ.get("SYSTEM_PULLREQUEST_SOURCEBRANCH", "").removeprefix("refs/heads/")}
    if extras.get("coverage"):
        body["coverage"] = extras["coverage"]
    if extras.get("history"):               # three counts; without them the server's verdict could differ from a local one
        body["history"] = extras["history"]
    if extras.get("external_findings"):
        print("diffverdict ci: note: --import-sarif findings are not sent to the server; pass SARIF via the API",
              file=sys.stderr)
    try:
        out = DiffVerdictClient().review(diff, title=ctx.title, description=ctx.description, **body)
    except ClientError as e:
        print(f"diffverdict ci: hosted review failed: {e}", file=sys.stderr)
        return None
    print(f"DiffVerdict: recorded as {out.get('id')} · {out.get('url')}")
    report = report_from_dict(out)
    if re.match(r"https?://[^\s()<>]+$", str(out.get("url") or "")):
        report.stats["url"] = out["url"]            # the comment links to it
    return report


def ci_config(repo: str, base: str, explicit: str | None = None,
              from_head: bool = False) -> tuple[dict[str, Any], str]:
    """The configuration to gate a PR with, and where it came from.

    The PR's own checkout is the change under review, so a diffverdict.toml in it is not trusted: read from
    there, a PR could switch rules off, lower thresholds, or point `[pillars.llm_review] command` at a
    program and run it in the CI job with the job's token. The version at the base (merge base) commit is
    what the maintainers merged, so that is what's used, for the default file names and for a `--config`
    path inside the repository alike. A `--config` file outside the repository or not tracked by git
    (written by the pipeline) is read as is, and `--config-from-head` (for pipelines that only build
    trusted branches) restores the old behaviour.
    """
    if from_head:
        return load_config(explicit, search_dir=repo), "head"
    names: tuple[str, ...] = CONFIG_NAMES
    if explicit:
        root = os.path.realpath(gitutil.toplevel(repo))
        rel = os.path.relpath(os.path.realpath(explicit), root)
        tracked = not rel.startswith("..") and gitutil.run_git(
            ["ls-files", "--", rel], root, check=False).strip() != ""
        if not tracked:
            return load_config(explicit), explicit
        names = (rel.replace(os.sep, "/"),)
    return committed_config(repo, base, names)


def config_changes(diff: str, explicit: str | None = None) -> list[str]:
    """Config files the diff touches (so the job can say the change isn't in effect yet)."""
    names = set(CONFIG_NAMES) | ({explicit.replace(os.sep, "/").removeprefix("./")} if explicit else set())
    touched = set(re.findall(r"^diff --git a/(\S+) b/(\S+)$", diff, re.M))
    return sorted({p for pair in touched for p in pair if p in names or p.rsplit("/", 1)[-1] in CONFIG_NAMES})


def add_parser(sub: argparse._SubParsersAction) -> None:
    c = sub.add_parser("ci", help="review the current PR/MR inside a CI system "
                                  "(GitHub, GitLab, Bitbucket, Azure Pipelines, Jenkins, CircleCI)")
    c.add_argument("--platform", choices=["auto", *PLATFORMS], default="auto")
    c.add_argument("--fail-on", choices=["fail", "review", "never"], default="fail",
                   help="fail: exit 1 only on FAIL (default); review: also exit 2 on REVIEW; never: exit 0")
    c.add_argument("--base", help="override the base commit or branch (needed outside a PR build)")
    c.add_argument("--base-branch", help="target branch to use when the CI system and forge don't say "
                                         "(CircleCI; diffed as origin/<branch>)")
    c.add_argument("--head", help="override the head commit")
    c.add_argument("--repo", help="repository path (default: cwd)")
    c.add_argument("--config", help="path to diffverdict.toml (default: the repository root's). A file tracked in "
                                    "the repository is read as it is on the base branch, not from the PR: the "
                                    "PR's copy is part of the change under review")
    c.add_argument("--config-from-head", action="store_true",
                   help="read diffverdict.toml from the checked-out PR instead of the base branch. Unsafe for "
                        "PRs from people who can't push to the base branch: they could rewrite the gate.")
    c.add_argument("--no-comment", dest="comment", action="store_false", help="don't post a PR/MR comment")
    c.add_argument("--no-annotations", dest="annotations", action="store_false",
                   help="GitHub / Azure: don't emit inline annotations")
    c.add_argument("--no-insights", dest="insights", action="store_false",
                   help="Bitbucket: don't publish a Code Insights report")
    c.add_argument("--markdown", help="also write the markdown report to this file")
    c.add_argument("--sarif", help="also write a SARIF report to this file")
    c.add_argument("--junit", help="also write a JUnit XML report to this file (Jenkins, Azure, CircleCI, Bitbucket)")
    c.add_argument("--codequality", help="write a GitLab Code Quality report here "
                                         "(GitLab default: gl-code-quality-report.json)")
    c.add_argument("--import-sarif", action="append", metavar="FILE",
                   help="merge findings from another analyzer's SARIF output, e.g. Semgrep or CodeQL (repeatable)")
    c.add_argument("--coverage", action="append", metavar="FILE",
                   help="show the changed lines that no test ran, from the coverage report of this job's tests "
                        "(LCOV, Cobertura, JaCoCo or coverage.py JSON; repeatable)")
    c.add_argument("--approve", action="store_true",
                   help="approve PASS pull requests that are low risk and touch no protected path, and withdraw the "
                        "approval when a later push stops qualifying ([actions] approve; GitHub, Gitea, GitLab, "
                        "Bitbucket)")
    c.add_argument("--request-reviewers", action="store_true",
                   help="on REVIEW, request the CODEOWNERS of the changed files and [actions.route] owners "
                        "(GitHub, Gitea, GitLab)")
    c.add_argument("--labels", action="store_true",
                   help="label the PR diffverdict/<decision>, diffverdict/risk-<level>, diffverdict/size-<size> "
                        "(GitHub, GitLab)")
    c.add_argument("--osv", action="store_true",
                   help="check every dependency the PR adds against OSV.dev: known malware fails, known "
                        "vulnerabilities need a human ([pillars.security] osv = true)")
    c.add_argument("--llm", action="store_true", help="add the LLM Review pillar (needs `pip install anthropic`)")
    c.add_argument("--agent-eval", metavar="RESULTS", help="agent-eval-kit results.json to gate on")
    c.add_argument("--agent-baseline", metavar="RESULTS", help="baseline results.json to compare against")
    c.set_defaults(func=run)
