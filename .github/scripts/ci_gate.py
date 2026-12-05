#!/usr/bin/env python3
"""Dual-vote CI admission gate & status reporter (`sec-bot/ci-agent` + Maintainer trust).

Runs exclusively from trusted `main` branch code (stdlib-only, zero pip dependencies).
Policy enforced:
  approved = ci_agent_ok AND (author_is_maintainer OR author_in_trusted_users OR maintainer_approved_this_sha)
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AGENT_STATUS_CONTEXT = "sec-bot/ci-agent"
MAINTAINER_STATUS_CONTEXT = "ci/maintainer-approved"
CI_STATUS_CONTEXT = "ci/omni-ci"
TRUST_BRANCH = "state/trusted-ci-users"
TRUST_FILE_PATH = "trusted_users.json"
DEFAULT_AGENT_LOGINS = frozenset({"sgl-omni-test-bot", "0xtoward-omni-sec-agent[bot]", "omni-sec-bot[bot]"})
MAINTAINER_PERMISSIONS = frozenset({"write", "maintain", "admin"})
MAINTAINER_STATUS_CREATOR = "github-actions[bot]"
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")


@dataclass(frozen=True, kw_only=True)
class GateDecision:
    approved: bool
    ci_agent_state: str | None
    ci_agent_ok: bool
    author_is_maintainer: bool
    author_in_trusted_users: bool
    maintainer_approved_this_sha: bool
    reason: str


def append_github_outputs(output_path: Path, values: Mapping[str, str]) -> None:
    with output_path.open("a", encoding="utf-8") as fh:
        for k, v in values.items():
            fh.write(f"{k}={v}\n")


def latest_status_for_context(
    statuses: list[Mapping[str, Any]],
    context: str,
    allowed_creators: frozenset[str] | set[str],
) -> tuple[str | None, str | None]:
    """Return (state, creator_login) for the newest trusted status matching `context`."""
    allowed_lower = {c.lower() for c in allowed_creators}
    for st in statuses:
        if st.get("context") != context:
            continue
        creator = st.get("creator")
        login = creator.get("login") if isinstance(creator, Mapping) else None
        if not isinstance(login, str) or login.lower() not in allowed_lower:
            continue
        state = st.get("state")
        return (str(state) if state is not None else None), login
    return None, None


def evaluate_ci_gate(
    *,
    is_draft: bool,
    author_login: str,
    statuses: list[Mapping[str, Any]],
    author_permission: str | None,
    trusted_users: Mapping[str, Any],
    allowed_agent_logins: frozenset[str] | set[str] = DEFAULT_AGENT_LOGINS,
    maintainer_status_creator: str = MAINTAINER_STATUS_CREATOR,
) -> GateDecision:
    """Pure decision function for dual-vote CI admission."""
    agent_state, _ = latest_status_for_context(statuses, AGENT_STATUS_CONTEXT, allowed_agent_logins)
    ci_agent_ok = agent_state == "success"
    agent_logins_lower = {a.lower() for a in allowed_agent_logins}
    author_is_maintainer = (author_permission in MAINTAINER_PERMISSIONS) and (
        author_login.lower() not in agent_logins_lower
    )

    trusted_lower = {str(k).lower() for k in trusted_users.keys()}
    author_in_trusted_users = bool(author_login) and author_login.lower() in trusted_lower

    maint_state, _ = latest_status_for_context(
        statuses, MAINTAINER_STATUS_CONTEXT, {maintainer_status_creator}
    )
    maintainer_approved_this_sha = maint_state == "success"

    maintainer_ok = author_is_maintainer or author_in_trusted_users or maintainer_approved_this_sha

    if is_draft:
        return GateDecision(
            approved=False,
            ci_agent_state=agent_state,
            ci_agent_ok=ci_agent_ok,
            author_is_maintainer=author_is_maintainer,
            author_in_trusted_users=author_in_trusted_users,
            maintainer_approved_this_sha=maintainer_approved_this_sha,
            reason="Blocked: PR is still marked as draft.",
        )

    if not ci_agent_ok:
        state_desc = agent_state or "missing/timeout"
        return GateDecision(
            approved=False,
            ci_agent_state=agent_state,
            ci_agent_ok=False,
            author_is_maintainer=author_is_maintainer,
            author_in_trusted_users=author_in_trusted_users,
            maintainer_approved_this_sha=maintainer_approved_this_sha,
            reason=f"Blocked: CI Agent ({AGENT_STATUS_CONTEXT}) is '{state_desc}', required 'success'.",
        )

    if not maintainer_ok:
        return GateDecision(
            approved=False,
            ci_agent_state=agent_state,
            ci_agent_ok=True,
            author_is_maintainer=False,
            author_in_trusted_users=False,
            maintainer_approved_this_sha=False,
            reason=f"Blocked: CI Agent passed, waiting for maintainer /approve-ci for @{author_login}.",
        )

    trust_via = (
        "maintainer-author"
        if author_is_maintainer
        else ("trusted-user" if author_in_trusted_users else "commit-approved")
    )
    return GateDecision(
        approved=True,
        ci_agent_state=agent_state,
        ci_agent_ok=True,
        author_is_maintainer=author_is_maintainer,
        author_in_trusted_users=author_in_trusted_users,
        maintainer_approved_this_sha=maintainer_approved_this_sha,
        reason=f"Authorized: {AGENT_STATUS_CONTEXT}=success & maintainer={trust_via}.",
    )


def gh_api(
    token: str,
    repo: str,
    path: str,
    *,
    method: str = "GET",
    payload: Mapping[str, Any] | None = None,
    query: Mapping[str, str] | None = None,
) -> Any:
    url = f"https://api.github.com/repos/{repo}/{path.lstrip('/')}"
    if query:
        url = f"{url}?{urllib.parse.urlencode(query)}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "sglang-omni-ci-gate/1.0",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def fetch_commit_statuses(token: str, repo: str, sha: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for page in range(1, 5):
        batch = gh_api(token, repo, f"commits/{sha}/statuses", query={"per_page": "100", "page": str(page)})
        if not isinstance(batch, list) or not batch:
            break
        out.extend(x for x in batch if isinstance(x, dict))
        if len(batch) < 100:
            break
    return out


def fetch_collaborator_permission(token: str, repo: str, username: str) -> str | None:
    if not username:
        return None
    quoted = urllib.parse.quote(username, safe="")
    try:
        resp = gh_api(token, repo, f"collaborators/{quoted}/permission")
    except urllib.error.HTTPError as err:
        if err.code in (403, 404):
            return None
        raise
    perm = resp.get("permission") if isinstance(resp, Mapping) else None
    return str(perm) if isinstance(perm, str) else None


def fetch_trusted_users(token: str, repo: str) -> dict[str, Any]:
    try:
        resp = gh_api(token, repo, f"contents/{TRUST_FILE_PATH}", query={"ref": TRUST_BRANCH})
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return {}
        raise
    if not isinstance(resp, Mapping) or not resp.get("content"):
        return {}
    decoded = json.loads(base64.b64decode(resp["content"]).decode("utf-8"))
    users = decoded.get("trusted_users") if isinstance(decoded, Mapping) else None
    return dict(users) if isinstance(users, Mapping) else {}


def post_commit_status(
    token: str,
    repo: str,
    sha: str,
    *,
    context: str,
    state: str,
    description: str,
    target_url: str = "",
) -> None:
    if not SHA40_RE.fullmatch(sha):
        raise ValueError(f"Refusing to post status on invalid SHA: {sha!r}")
    body: dict[str, Any] = {
        "state": state,
        "context": context,
        "description": description[:140],
    }
    if target_url:
        body["target_url"] = target_url
    gh_api(token, repo, f"statuses/{sha}", method="POST", payload=body)


def resolve_pr_context(token: str, repo: str) -> tuple[int, str, str, bool]:
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    if event_name == "pull_request_target":
        ev_path = os.environ.get("GITHUB_EVENT_PATH", "")
        if not ev_path:
            raise RuntimeError("GITHUB_EVENT_PATH is unset")
        ev = json.loads(Path(ev_path).read_text(encoding="utf-8"))
        pr = ev.get("pull_request") or {}
        pr_num = int(pr["number"])
        head_sha = str((pr.get("head") or {}).get("sha") or "")
        author = str((pr.get("user") or {}).get("login") or "")
        is_draft = bool(pr.get("draft", False))
        return pr_num, head_sha, author, is_draft

    if event_name == "workflow_dispatch":
        raw_pr = os.environ.get("PR_NUMBER", "").strip()
        expected_sha = os.environ.get("EXPECTED_HEAD_SHA", "").strip()
        if not raw_pr:
            raise RuntimeError("workflow_dispatch requires PR_NUMBER input")
        pr_num = int(raw_pr)
        pr = gh_api(token, repo, f"pulls/{pr_num}")
        head_sha = str((pr.get("head") or {}).get("sha") or "")
        if expected_sha and head_sha != expected_sha:
            # The PR advanced since dispatch; keep going on the current head
            # instead of hard-failing, since the agent already posted status.
            print(
                f"[ci-gate] PR #{pr_num} moved from {expected_sha[:12]} to "
                f"{head_sha[:12]}; continuing with current head."
            )
        author = str((pr.get("user") or {}).get("login") or "")
        is_draft = bool(pr.get("draft", False))
        return pr_num, head_sha, author, is_draft

    raise RuntimeError(f"Unsupported trigger event for CI gate: {event_name!r}")


def current_run_url(repo: str) -> str:
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    return f"{server}/{repo}/actions/runs/{run_id}" if run_id else ""


def cmd_gate(args: argparse.Namespace) -> int:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or not repo:
        raise RuntimeError("GITHUB_TOKEN and GITHUB_REPOSITORY must be set")

    allowed_agents_raw = os.environ.get("SECBOT_AGENT_LOGINS", "")
    allowed_agents = (
        frozenset(x.strip() for x in allowed_agents_raw.split(",") if x.strip())
        if allowed_agents_raw.strip()
        else DEFAULT_AGENT_LOGINS
    )

    pr_num, head_sha, author, is_draft = resolve_pr_context(token, repo)
    if not SHA40_RE.fullmatch(head_sha):
        raise RuntimeError(f"Invalid head_sha={head_sha!r} on PR #{pr_num}")

    run_url = current_run_url(repo)
    post_commit_status(
        token,
        repo,
        head_sha,
        context=CI_STATUS_CONTEXT,
        state="pending",
        description="Checking CI Agent (M1 Air Sec-Bot) & maintainer trust...",
        target_url=run_url,
    )

    try:
        # Poll until M1 Air Sec-Bot finishes auditing this commit SHA (or timeout).
        deadline = time.time() + max(0, args.poll_seconds)
        statuses = fetch_commit_statuses(token, repo, head_sha)
        agent_state, _ = latest_status_for_context(statuses, AGENT_STATUS_CONTEXT, allowed_agents)
        while agent_state not in ("success", "failure") and time.time() < deadline:
            time.sleep(max(1, args.poll_interval))
            statuses = fetch_commit_statuses(token, repo, head_sha)
            agent_state, _ = latest_status_for_context(statuses, AGENT_STATUS_CONTEXT, allowed_agents)

        author_perm = fetch_collaborator_permission(token, repo, author)
        trusted_users = fetch_trusted_users(token, repo)
        decision = evaluate_ci_gate(
            is_draft=is_draft,
            author_login=author,
            statuses=statuses,
            author_permission=author_perm,
            trusted_users=trusted_users,
            allowed_agent_logins=allowed_agents,
        )

        append_github_outputs(
            args.github_output,
            {
                "approved": "true" if decision.approved else "false",
                "exact_sha": head_sha,
                "pr_number": str(pr_num),
                "author": author,
                "reason": decision.reason,
            },
        )
        print(
            f"[ci-gate] PR #{pr_num} ({head_sha[:12]}) author=@{author} perm={author_perm} "
            f"trusted={decision.author_in_trusted_users} agent={decision.ci_agent_state} "
            f"approved={decision.approved} | {decision.reason}"
        )

        if not decision.approved:
            post_commit_status(
                token,
                repo,
                head_sha,
                context=CI_STATUS_CONTEXT,
                state="failure",
                description=decision.reason,
                target_url=run_url,
            )
            return 1

        post_commit_status(
            token,
            repo,
            head_sha,
            context=CI_STATUS_CONTEXT,
            state="pending",
            description="Dual-vote passed — executing CI checks...",
            target_url=run_url,
        )
        return 0
    except Exception as exc:
        post_commit_status(
            token,
            repo,
            head_sha,
            context=CI_STATUS_CONTEXT,
            state="failure",
            description=f"CI gate error: {exc}",
            target_url=run_url,
        )
        raise


def cmd_report(args: argparse.Namespace) -> int:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or not repo:
        raise RuntimeError("GITHUB_TOKEN and GITHUB_REPOSITORY must be set")

    sha = args.sha.strip()
    run_url = current_run_url(repo)
    ok = args.result == "success"
    post_commit_status(
        token,
        repo,
        sha,
        context=CI_STATUS_CONTEXT,
        state="success" if ok else "failure",
        description=(
            "Dual-vote authorized CI passed."
            if ok
            else f"Dual-vote CI job finished with state '{args.result}'."
        ),
        target_url=run_url,
    )
    print(f"[ci-report] {sha[:12]} -> {CI_STATUS_CONTEXT}={'success' if ok else 'failure'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("gate", help="Evaluate dual-vote CI gate and emit GitHub outputs")
    g.add_argument("--github-output", type=Path, required=True)
    g.add_argument("--poll-seconds", type=int, default=150)
    g.add_argument("--poll-interval", type=int, default=4)

    r = sub.add_parser("report", help="Publish final ci/omni-ci commit status")
    r.add_argument("--sha", required=True)
    r.add_argument("--result", required=True)

    args = ap.parse_args()
    if args.cmd == "gate":
        return cmd_gate(args)
    return cmd_report(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as err:
        print(f"[ci_gate] FATAL: {err}", file=sys.stderr)
        raise SystemExit(1)
