"""Shared builder/review prompt helpers and backend capabilities for Linear and GitHub.

Pure functions with zero module-level I/O or host state. Keeps gh_issues.py
label/comment/owner-answer semantics and Mac/Linear defaults untouched.
"""
import re

BLOCKED_LINE = re.compile(r"^[\s*>-]*BLOCKED:[\s*]*(.+)", re.M)
AGY_NOISE = re.compile(r"^root agent idle;|\(`task-\d+`\)|Not pushed and no PR opened"
                       r"|^terminating \d+ background task\(s\) on exit|^error: interrupted")
AGY_INTERRUPTED = re.compile(r"^error: interrupted\s*$", re.M)  # the job was stopped: its talk is not a report
AGY_WARNING = re.compile(r"^warning: Invalid .*?^Fix: replace [^\n]*\n?", re.S | re.M)
REPORT_MAX = 24000  # GitHub takes 65536 characters in a PR body


def capabilities(backend):
    """Capability flags for a backend so callers check capabilities instead of raw backend names."""
    is_gh = backend == "github"
    return {
        "supports_labels": is_gh,
        "uses_cyrus": not is_gh,
        "auto_closes_refs": is_gh,
        "body_has_pr_lint": not is_gh,
        "records_doing": is_gh,
        "report_only_fix": is_gh,
    }


def builder_prompt(backend, key, text, repo, lane_mark, lessons, github_rule, linear_rule,
                   pr_lint_path="~/.forgewright/factory/pr_lint.py"):
    """Build the side-lane builder prompt for either GitHub or Linear."""
    if backend == "github":
        return (f"[{lane_mark}] You work on GitHub issue {key} ({repo}) in this git worktree. Follow AGENTS.md. "
                "Stay in this folder: never cd out of it, and never read or change another repository or checkout.\n\n"
                f"{text}{lessons}"
                "\n\nCommit your work on this branch. Do not push and do not open a PR; the factory does that. "
                f"{github_rule} "
                f"Before you end, run `python3 {pr_lint_path}` in this worktree and fix every finding (no scratch files or stray sidecars). "
                "Put your final summary and each acceptance command's verbatim pass output between standalone lines BEGIN PR REPORT and END PR REPORT. The report starts with one line `In short: ...`: at most 30 plain words for a reader who does not code, what is different now, with no file or function names. Keep the rest brief. Keep BLOCKED inside if applicable.")
    return (f"You work on Linear issue {key} in this git worktree. Follow AGENTS.md (red/green TDD; run "
            f"simulator tests only the way AGENTS.md says; never use the iPhone 17 simulator).\n\n{text}"
            f"{lessons}\n\n"
            "Commit your work on this branch. Do not push and do not open a PR; the factory does that. "
            f"{linear_rule} "
            "Put your final report between standalone lines BEGIN PR REPORT and END PR REPORT: what changed, what you "
            "tested at which head SHA, what is not done, and the whole `## Acceptance checklist`. It becomes the whole PR "
            "body, also after a fix round, so give all of it each time. Before you end, save it to .factory/REPORT.md, run "
            "`python3 ~/.cyrus/factory/pr_lint.py --report .factory/REPORT.md` and fix every finding.")


def agy_fix_text(number, task, title, description, review):
    """The fix-round prompt. A rewritten history cannot be pushed."""
    return (f"Fix round for PR #{number}. {task} Add new commits on top of the branch. "
            f"Do not reset, rebase, amend or squash: the factory pushes without force.\n\n"
            f"Title: {title}\n\n{description or ''}\n\n{review}")


def leftover_message(backend, key, title=""):
    """Commit message for uncommitted edits left by a side-lane run."""
    if backend != "github" or not (title or "").strip():
        return f"{key}: Antigravity changes (committed by the factory)"
    number = key.split("-")[-1]
    m = re.match(r"^\s*([A-Z][A-Z0-9]*-[0-9]+[a-z]?):\s*(.+)$", title)
    card, summary = (m.group(1), m.group(2)) if m else (key, title.strip())
    return f"{card} (#{number}): {summary.strip()}"


def whole_report(log, report_max=REPORT_MAX):
    """Extract the builder's report from a side lane's log, preferring BEGIN/END PR REPORT markers."""
    text = "\n".join(l for l in AGY_WARNING.sub("", log or "").split("\n") if not AGY_NOISE.search(l)).strip()
    marked = re.findall(r"^BEGIN PR REPORT\s*$\n(.*?)^END PR REPORT\s*$", text, re.S | re.M)
    if marked:
        text = marked[-1].strip()
    elif AGY_INTERRUPTED.search(log or ""):
        return ""  # a stopped job's narration became the PR summary (2026-12-24)
    else:
        text = re.sub(r"^(?:BEGIN|END) PR REPORT\s*$\n?", "", text, flags=re.M)
        heading = re.search(r"^#{1,4} \S", text, re.M)  # talk about running jobs comes before the first heading
        text = text[heading.start():] if heading else text
    return text if len(text) <= report_max else text[-report_max:].split("\n", 1)[-1]


def report_only_fix_ready(backend, pr, log_text, refreshed, clean_fn=None):
    """GitHub side-lane fix round with 0 commits: accept a fresh, unblocked BEGIN/END PR REPORT once per head SHA."""
    if not capabilities(backend)["report_only_fix"] or not pr or pr.get("headRefOid") in refreshed:
        return False
    cleaned = clean_fn(log_text or "") if clean_fn else (log_text or "")
    lines = cleaned.strip().splitlines()
    if "BEGIN PR REPORT" not in lines:
        return False
    start = len(lines) - lines[::-1].index("BEGIN PR REPORT")
    if "END PR REPORT" not in lines[start:]:
        return False
    report = "\n".join(lines[start:lines.index("END PR REPORT", start)]).strip()
    return bool(report) and not re.search(r"^[\s*>-]*BLOCKED:", report, re.M)


def blocked_reason(pr_body, backend="linear"):
    """The builder's own `BLOCKED: <reason>` in the PR body, or ''."""
    if backend != "github":
        return ""
    found = BLOCKED_LINE.findall(pr_body or "")
    return found[-1].strip() if found else ""
