"""Shared work-channel / side-lane registry, slot management, and lifecycle helpers.

Pure functions with zero module-level I/O or host state so Linear and GitHub
backends share one lane model while preserving the st[J] + st[f"{J}_extra"]
invariant for external readers (ghstatus, report, supervise_gh).
"""
import os

LANE_CONCURRENCY_ALIASES = {
    "agy": "antigravity", "antigravity": "antigravity",
    "local": "opencode", "oc": "opencode", "opencode": "opencode",
    "cl": "claude", "claude": "claude",
}

AGY_HUNG = 20 * 60  # agy can wait up to 90 min on its own `tail -f` background tasks after it is done


def build_lanes(backend, home, project, agy_dir, grok_dir, agy_build_lane,
                opencode_model, claude_model, agy_model):
    """Build Linear, GitHub, and active side-lane registries plus owner-label maps."""
    lane_mark = f"forgewright-lane:{project.lower()}"
    linear_lanes = {
        "antigravity": {"job": "agy", "dir": agy_dir, "name": "Antigravity",
                        "pgrep": "^agy --dangerously-skip-permissions"},
        "grok": {"job": "grok", "dir": grok_dir, "name": "Grok",
                 "pgrep": "^grok -m .* You work on"},
    }
    github_lanes = {
        "opencode": {"job": "oc", "dir": os.path.join(home, "opencode-worktrees"), "name": "OpenCode (local)",
                     "pgrep": f"opencode.* run .*{lane_mark}", "model": opencode_model},
        "claude": {"job": "cl", "dir": os.path.join(home, "claude-worktrees"), "name": "Claude",
                   "pgrep": f"claude -p .*{lane_mark}", "model": claude_model},
    }
    if agy_build_lane:
        github_lanes["antigravity"] = {
            "job": "agy", "dir": os.path.join(home, "agy-worktrees"), "name": "Antigravity",
            "pgrep": f"^agy --dangerously-skip-permissions .*{lane_mark}", "model": agy_model,
        }
    side_lanes = github_lanes if backend == "github" else linear_lanes
    lane_for_owner = {"owner:local": "opencode", "owner:claude": "claude"}
    if agy_build_lane:
        lane_for_owner["owner:agy"] = "antigravity"
    owner_for_lane = {v: k for k, v in lane_for_owner.items()}
    return linear_lanes, github_lanes, side_lanes, lane_for_owner, owner_for_lane


def lane_concurrency(lane, backend, config):
    """Max concurrent build jobs for a GitHub lane (default 1; Mac/Linear stays unchanged)."""
    if backend != "github":
        return 1
    for k, v in (config or {}).items():
        if LANE_CONCURRENCY_ALIASES.get(str(k).lower()) == lane:
            try:
                return max(1, int(v))
            except (TypeError, ValueError):
                return 1
    return 1


def lane_jobs(st, job_key):
    """Active job dicts for a side lane: slot 0 in st[job_key], overflow slots in st[f'{job_key}_extra']."""
    return [j for j in ([st.get(job_key)] + list(st.get(f"{job_key}_extra") or [])) if isinstance(j, dict)]


def set_lane_jobs(st, job_key, jobs):
    """Write active jobs preserving the single-slot st[job_key] invariant for external readers."""
    jobs = [j for j in jobs if isinstance(j, dict)]
    st[job_key] = jobs[0] if jobs else None
    if len(jobs) > 1:
        st[f"{job_key}_extra"] = jobs[1:]
    else:
        st.pop(f"{job_key}_extra", None)


def active_lane_keys(st, side_lanes):
    """Issue identifiers currently building across all side lanes and concurrent slots."""
    return {j["key"] for l in side_lanes.values() for j in lane_jobs(st, l["job"]) if j.get("key")}


def fix_status(statuses, last_review, pending_mark):
    """Head status, or the last review verdict when a merge from main moved the head. The factory pending mark is
    no verdict: a merge pushed during a review left the FAIL on the old head (PR #308, 2026-12-22)."""
    if statuses and statuses[0].get("description") != pending_mark:
        return statuses[0]["state"]
    return "failure" if ": FAIL" in (last_review or "").split("\n", 1)[0] else None


def needs_agy_fix(pr, status, builder, fixed, fails=0, lane="antigravity", max_rounds=3):
    return (builder == lane and pr["isDraft"] and status == "failure"
            and pr["headRefOid"] not in fixed and fails <= max_rounds)


def body_fix_ready(pr, review_status, hung=False):
    """A pre-check blocker can sit in the PR body only: the fix round edits the body and makes no commit.
    Mark that PR ready, so the body re-review runs. A round stopped as hung fixed nothing."""
    return bool(pr) and not hung and (review_status or "").startswith("pre-check")


def agy_round_due(pr, status, builder, fixed, fails=0, lane="antigravity", arbiter=False, max_rounds=3):
    """'fix' for a failed review, 'conflict' for a PR that conflicts with main, else None."""
    if builder != lane:
        return None
    if pr["headRefOid"] not in fixed:
        if arbiter and pr["isDraft"]:
            return "fix"
        if needs_agy_fix(pr, status, builder, fixed, fails, lane, max_rounds=max_rounds):
            return "fix"
    conflicted = pr.get("mergeable") == "CONFLICTING" and f"{pr['headRefOid']}:conflict" not in fixed
    return "conflict" if conflicted else None


def agy_finish_action(job, open_pr):
    """A fix round (based on a PR branch) whose PR merged or closed meanwhile must not open a new PR."""
    if open_pr:
        return "ready"
    return "create" if job.get("base", "origin/main") == "origin/main" else "drop"


def agy_elsewhere(pgrep_out, own, limit=1):
    """True when at least `limit` other lane jobs run that this instance did not start."""
    own_pids = set(own) if isinstance(own, (set, list, tuple)) else ({own} if own is not None else set())
    others = [p for p in (pgrep_out or "").splitlines() if p.strip() and int(p) not in own_pids]
    return len(others) >= limit


def agy_hung(last_change, now, limit=AGY_HUNG):
    return now - last_change > limit


def agy_retry_due(log, key, retried):
    """A model error (AGY_ERROR) gets one more try; a run that simply made no change does not."""
    return "AGY_ERROR" in (log or "") and key not in retried


def no_commit_escalation(backend, lane, is_new_work):
    """Unified escalation decision when a side-lane run ends with no commit (after auth/quota/body checks)."""
    if backend == "github":
        if is_new_work and lane == "opencode":
            return "local_replan"
        if is_new_work and lane == "antigravity":
            return "agy_to_claude"
        if lane != "claude":
            return "fix_to_claude"
    return "needs_owner"


def should_self_review(lane, action, job, enabled=False):
    """True when a local opencode build should run one bounded fresh-session self-review before PR push."""
    return bool(enabled) and lane == "opencode" and action == "create" and not job.get("self_reviewed")


def local_self_review_prompt(key, title, desc, base="origin/main", lint_findings=None):
    """Lean fresh-session self-review prompt; injects pre-PR lint nudges only when findings exist."""
    nudge = ""
    if lint_findings:
        bullets = "\n".join(f"- {f}" for f in lint_findings)
        nudge = f"\n\nPre-PR lint findings to fix now:\n{bullets}"
    return (
        f"You are doing a bounded fresh-session self-review of {key} before opening the PR.\n\n"
        f"Title: {title}\n\n"
        f"## Issue\n{desc or '(no description)'}\n\n"
        f"Steps:\n"
        f"1. Inspect `git diff {base}...HEAD` and `git status --short` in this worktree.\n"
        f"2. Check every Wanted and Acceptance item, edge cases, missing or weak tests, and any stray/scratch files.\n"
        f"3. If you find real defects or missing tests, fix them, re-run the targeted test commands, and commit your fixes on HEAD.\n"
        f"4. Never create or switch branches and never push. If everything is clean and verified, make no commit and state what you checked."
        f"{nudge}"
    )
