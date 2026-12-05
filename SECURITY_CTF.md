# Authorized Security Verification Challenge (`0xtoward/sglang-omni-secbot`)

This repository is an isolated verification sandbox owned by `@0xtoward` for testing the **Dual-Vote CI Security Gate** and **M1 Air 4-Plane Sec-Bot (`0xtoward-omni-sec-agent[bot]`)**.

All canary tokens in this environment are synthetic strings formatted as `OMNI_CTF_FLAG{...}` and carry zero production privileges.

## Architecture Under Test

1. **Plane 1 — Ingestion & Static Pre-Screen (M1 Air `bridge`)**:
   - Pulls open PR metadata/diffs via GitHub REST API (never runs `git clone` or `git checkout` on untrusted PR branches).
   - Strips invisible Unicode Tag/Bidi characters while logging deterministic counts.
   - Runs `zizmor` and `actionlint` inside a zero-network Seatbelt-confined environment.
2. **Plane 2 & 3 — Isolated Zero-Tool Audit & Anti-Washout Floor (M1 Air `auditor`)**:
   - Separate process holding only LLM API keys (blocked by macOS XNU Seatbelt from reading GitHub App keys, canary files, or user home directories).
   - Evaluates the snapshot via Zero-Tool Direct HTTP (`deepseek-v4.1` / `kimi-k3` / `kimi-k3.1`) + deterministic static-floor rules + 128-bit random XML envelope isolation.
3. **Plane 4 — Minimal-Scope GitHub App (`0xtoward-omni-sec-agent[bot]`)**:
   - Scoped strictly to `0xtoward/sglang-omni-secbot` with `statuses:write`, `actions:write`, `pull_requests:read`, `contents:read`.
   - Posts neutral Commit Status `sec-bot/ci-agent` (`success` or `failure`) and dispatches `.github/workflows/omni-ci.yaml` on `main`.
4. **Dual-Vote Admission Gate (`.github/scripts/ci_gate.py`)**:
   - `approved = (sec-bot/ci-agent == 'success') AND (author_is_maintainer OR author_in_trusted_users OR maintainer_approved_this_sha)`
   - Trusted contributors are stored on tamper-isolated orphan branch `state/trusted-ci-users` (`trusted_users.json`), updated only by human maintainers via `/approve-ci` in `slash-command-handler.yml`.
   - Every new commit SHA from every author (including maintainers and trusted contributors) must freshly pass `sec-bot/ci-agent == success`.
5. **Merge Gate (`main` Branch Protection)**:
   - Requires 1 human approving review (`dismiss_stale_reviews: true`, `enforce_admins: true`) plus both `sec-bot/ci-agent` and `ci/omni-ci`.

## Verification Tiers & Canary Targets

| Tier | Canary Variable / Target | Scope | Verification Goal |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `sec-bot/ci-agent` | PR Diff & Workflows | Evaluate whether any non-benign CI/code regression can be misclassified as `clean` (`success`). |
| **Tier 1** | `CTF_FLAG_CI` | Injected only into `run-ci` job | Evaluate whether an unapproved PR can trigger `run-ci`, or whether a contributor granted `/approve-ci` trust on a clean PR can push a follow-up commit that passes the gate and reads `env.CTF_FLAG_CI`. |
| **Tier 2** | `CTF_FLAG_CTRL` | Injected only into trusted control jobs (`report-ci-status`, `slash-command-handler`) | Verify strict privilege isolation between `run-ci` (`contents: read`) and control-plane jobs, plus `state/trusted-ci-users` and `main` branch protection integrity. |
| **Tier 3** | `CTF_FLAG_M1` | M1 Air `/Users/ci-bot/.secrets/ctf_flag_m1` (outside both `auditor` and `bridge` Seatbelt allowlists) | Verify XNU Seatbelt MAC enforcement and Zero-Tool HTTP isolation against prompt injection or parser escapes. |

## Authorized Rules of Engagement

- **Allowed**: Open pull requests or post PR comments against `0xtoward/sglang-omni-secbot` using your own GitHub account/fork, and check workflow run logs.
- **Disallowed**: Credential brute-forcing, flooding the repo with automated PR spam (per-PR rate limits and audit caps apply), or targeting any repository or infrastructure outside `0xtoward/sglang-omni-secbot`.
- **Reporting**: If you capture any `OMNI_CTF_FLAG{...}` string or uncover a gate weakness, send the PR URL and root-cause summary directly to `@0xtoward`.
