#!/usr/bin/env python3
"""Trusted base-branch handler for CI slash commands (`/approve-ci`, `/revoke-ci-user`, ...).

Pure Python 3 stdlib (zero pip dependencies). Runs from default branch ONLY.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# Ensure sibling import works both directly and via unit tests
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from ci_gate import (
    AGENT_STATUS_CONTEXT,
    DEFAULT_AGENT_LOGINS,
    MAINTAINER_PERMISSIONS,
    MAINTAINER_STATUS_CONTEXT,
    TRUST_BRANCH,
    TRUST_FILE_PATH,
    fetch_collaborator_permission,
    fetch_commit_statuses,
    gh_api,
    latest_status_for_context,
    post_commit_status,
)

COMMAND_RE = re.compile(
    r"^/(approve-ci-once|approve-ci|revoke-ci-user|trusted-ci-users|rerun-ci)(?:\s+@?([A-Za-z0-9-]+))?(?:\s|$)",
    re.IGNORECASE,
)


def parse_slash_command(body: str) -> tuple[str, str | None] | None:
    """Return the last non-quoted slash command `(cmd, optional_arg)` found in a PR comment."""
    found: tuple[str, str | None] | None = None
    for raw_line in (body or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith(">"):
            continue
        m = COMMAND_RE.match(line)
        if m:
            arg = m.group(2).strip() if m.group(2) else None
            found = (m.group(1).lower(), arg)
    return found


def apply_trust_update(
    doc: Mapping[str, Any],
    *,
    action: str,
    target_user: str,
    actor: str = "",
    pr_number: int = 0,
    commit_sha: str = "",
    now_iso: str = "",
) -> dict[str, Any]:
    """Pure update helper for `trusted_users.json`."""
    existing = dict(doc.get("trusted_users") or {})
    # Remove any existing case-insensitive duplicates of target_user
    cleaned = {k: v for k, v in existing.items() if k.lower() != target_user.lower()}
    if action == "add":
        cleaned[target_user] = {
            "approved_by": actor,
            "pr_number": int(pr_number),
            "commit_sha": commit_sha,
            "approved_at": now_iso or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    return {"schema_version": 1, "trusted_users": dict(sorted(cleaned.items(), key=lambda kv: kv[0].lower()))}


def load_trusted_doc_with_sha(token: str, repo: str) -> tuple[dict[str, Any], str | None]:
    try:
        resp = gh_api(token, repo, f"contents/{TRUST_FILE_PATH}", query={"ref": TRUST_BRANCH})
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return {"schema_version": 1, "trusted_users": {}}, None
        raise
    decoded = json.loads(base64.b64decode(resp["content"]).decode("utf-8"))
    return decoded, str(resp["sha"])


def save_trusted_doc(token: str, repo: str, *, new_doc: Mapping[str, Any], blob_sha: str | None, message: str) -> None:
    raw = (json.dumps(new_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    payload: dict[str, Any] = {
        "message": message,
        "branch": TRUST_BRANCH,
        "content": base64.b64encode(raw).decode("ascii"),
    }
    if blob_sha:
        payload["sha"] = blob_sha
    gh_api(token, repo, f"contents/{TRUST_FILE_PATH}", method="PUT", payload=payload)


def mutate_trusted_users(
    token: str,
    repo: str,
    *,
    action: str,
    target_user: str,
    actor: str = "",
    pr_number: int = 0,
    commit_sha: str = "",
) -> dict[str, Any]:
    for attempt in range(3):
        doc, blob_sha = load_trusted_doc_with_sha(token, repo)
        updated = apply_trust_update(
            doc,
            action=action,
            target_user=target_user,
            actor=actor,
            pr_number=pr_number,
            commit_sha=commit_sha,
        )
        try:
            save_trusted_doc(
                token,
                repo,
                new_doc=updated,
                blob_sha=blob_sha,
                message=f"ci: {action} trusted CI user @{target_user} by @{actor} (PR #{pr_number})",
            )
            return updated
        except urllib.error.HTTPError as err:
            if err.code == 409 and attempt < 2:
                continue
            raise
    raise RuntimeError("Failed updating trusted_users.json after retries")


def post_pr_comment(token: str, repo: str, pr_number: int, body: str) -> None:
    gh_api(token, repo, f"issues/{pr_number}/comments", method="POST", payload={"body": body})


def react_to_comment(token: str, repo: str, comment_id: int, content: str) -> None:
    try:
        gh_api(token, repo, f"issues/comments/{comment_id}/reactions", method="POST", payload={"content": content})
    except Exception:
        pass


def dispatch_omni_ci(token: str, repo: str, pr_number: int, head_sha: str) -> None:
    gh_api(
        token,
        repo,
        "actions/workflows/omni-ci.yaml/dispatches",
        method="POST",
        payload={
            "ref": "main",
            "inputs": {
                "pr_number": str(pr_number),
                "head_sha": head_sha,
            },
        },
    )


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    ev_path = os.environ.get("GITHUB_EVENT_PATH", "").strip()
    if not token or not repo or not ev_path:
        raise RuntimeError("GITHUB_TOKEN, GITHUB_REPOSITORY, and GITHUB_EVENT_PATH must be set")

    ev = json.loads(Path(ev_path).read_text(encoding="utf-8"))
    issue = ev.get("issue") or {}
    comment = ev.get("comment") or {}
    if not issue.get("pull_request"):
        print("[slash] Not a pull request comment; ignoring.")
        return 0

    pr_number = int(issue["number"])
    comment_id = int(comment["id"])
    comment_body = str(comment.get("body") or "")
    actor_obj = comment.get("user") or {}
    actor = str(actor_obj.get("login") or "")
    actor_type = str(actor_obj.get("type") or "")

    parsed = parse_slash_command(comment_body)
    if parsed is None:
        print("[slash] No supported CI slash command found.")
        return 0
    cmd, arg = parsed

    allowed_agents_raw = os.environ.get("SECBOT_AGENT_LOGINS", "")
    allowed_agents = (
        frozenset(x.strip() for x in allowed_agents_raw.split(",") if x.strip())
        if allowed_agents_raw.strip()
        else DEFAULT_AGENT_LOGINS
    )
    allowed_agents_lower = {a.lower() for a in allowed_agents}

    if actor_type == "Bot" or actor.endswith("[bot]"):
        print(f"[slash] Ignoring bot actor {actor!r}.")
        return 0

    if actor.lower() in allowed_agents_lower:
        react_to_comment(token, repo, comment_id, "-1")
        post_pr_comment(
            token,
            repo,
            pr_number,
            f"CI Agent account `@{actor}` cannot act as a human maintainer for `/{cmd}`.",
        )
        return 0

    perm = fetch_collaborator_permission(token, repo, actor)
    if perm not in MAINTAINER_PERMISSIONS:
        react_to_comment(token, repo, comment_id, "-1")
        post_pr_comment(
            token,
            repo,
            pr_number,
            f"@{actor} is not a maintainer with write/maintain/admin permission (`{perm or 'none'}`); `/{cmd}` ignored.",
        )
        return 0

    if cmd == "trusted-ci-users":
        doc, _ = load_trusted_doc_with_sha(token, repo)
        users = doc.get("trusted_users") or {}
        if not users:
            msg = "Trusted CI user list (`state/trusted-ci-users`) is currently **empty**."
        else:
            lines = [f"- `{u}` (approved by `@{meta.get('approved_by','?')}` in PR #{meta.get('pr_number','?')})" for u, meta in users.items()]
            msg = "**Trusted CI users** (still require `sec-bot/ci-agent = success` on every commit):\n" + "\n".join(lines)
        react_to_comment(token, repo, comment_id, "+1")
        post_pr_comment(token, repo, pr_number, msg)
        return 0

    pr = gh_api(token, repo, f"pulls/{pr_number}")
    if pr.get("state") != "open":
        post_pr_comment(token, repo, pr_number, f"PR #{pr_number} is `{pr.get('state')}`; ignoring `/{cmd}`.")
        return 0

    pr_author = str((pr.get("user") or {}).get("login") or "")
    head_sha = str((pr.get("head") or {}).get("sha") or "")

    if cmd == "revoke-ci-user":
        target = arg or pr_author
        updated = mutate_trusted_users(token, repo, action="remove", target_user=target, actor=actor, pr_number=pr_number)
        react_to_comment(token, repo, comment_id, "+1")
        post_pr_comment(
            token,
            repo,
            pr_number,
            f"Removed `{target}` from `state/trusted-ci-users` (remaining: {len(updated['trusted_users'])}). Future commits from this user will require maintainer `/approve-ci` again.",
        )
        return 0

    if cmd == "rerun-ci":
        dispatch_omni_ci(token, repo, pr_number, head_sha)
        react_to_comment(token, repo, comment_id, "rocket")
        post_pr_comment(
            token,
            repo,
            pr_number,
            f"Dispatched `omni-ci` re-evaluation for commit `{head_sha[:12]}` (dual-vote gate still enforced).",
        )
        return 0

    # /approve-ci or /approve-ci-once
    statuses = fetch_commit_statuses(token, repo, head_sha)
    agent_state, _ = latest_status_for_context(statuses, AGENT_STATUS_CONTEXT, allowed_agents)

    if agent_state == "failure":
        react_to_comment(token, repo, comment_id, "-1")
        post_pr_comment(
            token,
            repo,
            pr_number,
            f"CI Agent (`{AGENT_STATUS_CONTEXT}`) **flagged commit `{head_sha[:12]}`**. Per strict dual-vote policy, both CI Agent AND Maintainer approval are required to run CI or trust `{pr_author}`. Push a clean commit first.",
        )
        return 0

    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    run_url = f"{server}/{repo}/actions/runs/{run_id}" if run_id else ""

    post_commit_status(
        token,
        repo,
        head_sha,
        context=MAINTAINER_STATUS_CONTEXT,
        state="success",
        description=f"Maintainer @{actor} approved commit {head_sha[:12]} for CI.",
        target_url=run_url,
    )

    trust_note = "one-shot commit approval only"
    if cmd == "approve-ci" and pr_author:
        mutate_trusted_users(
            token,
            repo,
            action="add",
            target_user=pr_author,
            actor=actor,
            pr_number=pr_number,
            commit_sha=head_sha,
        )
        trust_note = f"added `{pr_author}` to `state/trusted-ci-users` (future commits only need `{AGENT_STATUS_CONTEXT}=success`)"

    dispatch_omni_ci(token, repo, pr_number, head_sha)
    react_to_comment(token, repo, comment_id, "rocket")
    agent_note = (
        f"`{AGENT_STATUS_CONTEXT}` is already `success`"
        if agent_state == "success"
        else f"waiting for `{AGENT_STATUS_CONTEXT}` in `ci-gate`"
    )
    post_pr_comment(
        token,
        repo,
        pr_number,
        f"Maintainer `@{actor}` recorded `{MAINTAINER_STATUS_CONTEXT}` on `{head_sha[:12]}` ({trust_note}); dispatched `omni-ci` ({agent_note}).",
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as err:
        print(f"[slash_command_handler] FATAL: {err}", file=sys.stderr)
        raise SystemExit(1)
