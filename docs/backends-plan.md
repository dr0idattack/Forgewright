# Plan: two backends — Linear + Cyrus, or GitHub Issues + custom launcher

Status: steps 1–6 done, Demo Game live · 2026-12-03 · First GitHub project: Demo Game (`example-owner/demogame`,
Godot, Linux host "linuxbox")

## Goal

One grayfactory, per-project choice of backend:

| | **Linear backend** (today) | **GitHub backend** (new) |
|---|---|---|
| Tracker | Linear issues, states, comments | GitHub Issues in the project repo; `fx:*` labels are the state |
| Launcher | Cyrus starts builder sessions on `@factory` mentions; liveness from `cyrus.log` | Factory starts builders itself, one job per lane (like today's Antigravity side lane): `opencode run` (local model) or `claude -p`; liveness from job PIDs in `state.json` |
| Host | macOS, launchd every 120 s | Linux, `systemd --user` timer every 120 s (launchd stays for Mac) |
| Gate | xcodebuild / Swift tests | Project command from config (Godot headless `--smoke` etc.) |

Everything after "a PR exists" stays shared: adversarial review from a different vendor,
fix rounds, arbiter, auto-merge on green main, main gate + red-main issue, healing,
stall alarm, owner mail.

## Principles

- **Appone does not change behavior.** Every step lands with the full suite green
  (except the 4 Mac-only `lockf` tests when run on Linux) and Linear is the default backend.
- **Seams, not rewrites.** `review.py` keeps its logic; Linear/Cyrus calls move behind two
  small interfaces, one call site at a time.
- **Local first, Claude guides.** GitHub projects default to: Claude writes the step plan
  (`local_plan`, already exists) → local model builds (opencode) → reviewer from another
  vendor (Claude) → arbiter (Opus) when stuck.

## Steps

1. **Per-project config** (`projects/<name>.toml`, loaded by `projectcfg.py`). Replaces the
   constants at the top of `review.py` (`PROJECT`, `REPO`, `SOURCE`, targeted tests, gate
   command, risk paths, owner names). `FACTORY_PROJECT` picks the file; env vars still
   override. Appone's file reproduces today's values exactly. *README "next step".*
   **Done:** `projectcfg.py`; order is env var → `factory.local.env` (only where read today)
   → `projects/<name>.toml` → today's default, so projects with no file are unchanged
   (`test_projectcfg.py` checks Appone and Appfive constants in a fresh interpreter).
   New settings: `backend`, `host`, `home` (lock/state/worktrees/main-gate folder),
   `targeted_tests`. Still Cyrus-bound (steps 3–4): `~/.cyrus/` worktree roots, Cyrus log
   and config, and the `~/.cyrus/factory/pr_lint.py` path in builder rules.
2. **Tracker interface** (`trackers/__init__.py`): `factory_issues()`, `issue(key)`,
   `comment(id, body, as_owner)`, `create_issue(title, desc, priority)`, `close_issue(key, body)`,
   `issue_state(key)`, `set_state(key, state)`. `trackers/linear.py` wraps the existing
   functions unchanged; `trackers/github.py` maps them to `gh issue …` and `fx:*` labels.
   Issue keys: `PLA-123` (Linear) / `DR-59` (GitHub: project prefix + issue number), so
   `issue_key(branch)` keeps working.
   **Done (in `review.py`, not a separate module):** the 31 inline `linear(...)` calls became
   named operations: `issue`, `issue_state`, `issue_comments`, `comment`, `create_issue`,
   `file_issue`, `close_issue`, `set_description` (with `unassign` / `to_todo`),
   `delegate_to_factory`, `remove_relation`, `upload`, `factory_issues`. With no tracker
   (Linear projects) each sends the exact query it sent before; `test_trackers.py` pins
   the query strings. Kept inside `review.py` because the tests replace `review.linear`.
   With `backend = "github"`, `TRACKER = gh_issues.GitHubTracker`, which returns the
   Linear issue shape (`identifier`, `state.type`, `delegate`, `comments.nodes`,
   `inverseRelations` from `Depends on: #n`), so the review logic is unchanged.
   Mapping: `fx:backlog`/`fx:paused` → backlog; `fx:plan`/`fx:plan-review`/`fx:ready` →
   unstarted; building/review/approved/merging/blocked/needs-owner → started; closed →
   completed (canceled if "not planned"). Delegated = unstarted or started, not
   `owner:human`, not blocked/needs-owner. Delegating sets `fx:building`. Comments the
   factory posts carry `<!-- factory -->` and read as the bot; other comments by the owner
   login read as the owner. Skipped on GitHub: Linear archiving and workspace stats;
   `upload` raises (Appone's sound previews only). Verified read-only against
   example-owner/demogame: 55 open issues, all backlog, none delegated.
3. **Launcher interface** (`launchers/__init__.py`): `start(issue, agent, text)`,
   `live()`, `finished()`. `launchers/cyrus.py` = today's `@mention` + `cyrus.log`.
   `launchers/lanes.py` generalizes `run_side` (Antigravity/Grok) into lanes that any
   project can use: `opencode-local`, `claude`. GitHub backend uses lanes only.
   **Done:** with `backend = "github"`, `SIDE_LANES` is `GITHUB_LANES` (`opencode`,
   `claude`) instead of Antigravity/Grok, and `main()` skips Cyrus dispatch and session
   tracking; the lanes are the only builders. `run_side` is reused as is (one job per lane,
   worktree, commit leftovers, push, PR, fix rounds on failed review, conflict rounds).
   New: `start_github_work` takes the oldest `fx:ready`/`fx:plan` issue whose `owner:local`
   (→ opencode) or `owner:claude` (→ claude) label picks the lane, tags it `[agent=<lane>]`,
   adds Claude's step plan (`local_plan`) when the lane model is local, moves it to
   `fx:building`, and starts `opencode run --auto -m <model>` or
   `claude -p … --allowedTools Read,Edit,Write,Grep,Glob,Bash` under `timeout`.
   Finish: PR opened → `fx:review`; fix pushed → `fx:review`; no commit, unpushable
   conflict or failed `gh pr create` → `fx:needs-owner`; out of quota → `fx:ready`.
   `issue_key` uses the project's `key_prefix` (`DR-12`, branch `opencode/dr-12`).
   Linux fixes found on the way: opencode config is `opencode.json` with a `provider`
   block (Mac: `.jsonc`, `providers`), model ids under `id` (Mac: `modelID`), and the
   llama.cpp server lists model names under `aliases`. `LinuxboxThinkingTests` now passes
   on Linux. Tests: `test_lanes.py` (Linear lanes, commands and prompt text unchanged;
   GitHub start/finish on fakes).
   Dry run on linuxbox against example-owner/demogame: nothing to start (all
   `fx:backlog`); local-model lane up; **Claude lane down: the Claude CLI on linuxbox is
   not logged in** (owner action).
4. **Linux host support** (found in step 3: `alarm`/mail reads `~/.cyrus/.env`; `heal`,
   `cleanup`, `adjust_slots`, simulator and Xcode-lock code are Mac/Cyrus-only; reviewer
   pool on linuxbox is Claude only, so a Claude-built PR needs a non-Claude reviewer or an
   owner-approved same-vendor exception): `systemd --user` unit + timer, opencode config path
   (`opencode.json` or `.jsonc`), skip Mac-only work (`adjust_slots`/`mac_load`, simulators,
   Xcode lock) unless the project config enables it. Fixes the Linux test failure in
   `LinuxboxThinkingTests` (config path).
   **Done:** `host = "linux"` runs no Mac upkeep (watchdog, DerivedData/simulator cleanup;
   `git worktree prune` instead). GitHub projects skip Cyrus work: session slots, the
   Cyrus half of `heal` (now `heal_cyrus`; GitHub keeps owner questions and `heal_prs`:
   ready, re-review, hand a stuck fix to Claude, arbiter), rebase requests and PR-comment
   relays (lanes run conflict rounds and read the review), and "forward" owner comments.
   Alarms also raise a desktop notification on Linux. Mail on Linux: `REPORT_EMAIL`,
   `FACTORY_MAIL_FROM`, `FACTORY_SMTP_PASSWORD` in `factory.local.env`; without a password
   the mail stays queued (no Mail.app). Project settings: `gate_command` (empty = no main
   gate) and `reviewers` (Demo Game: Claude; Claude-built PRs then get a Claude review,
   per the owner's 2026-11-18 rule that the builder's vendor reviews when nothing else is
   up). The Claude reviewer uses the found CLI when `claude` is not on PATH. `main()`
   creates the project home. `systemd/` has `grayfactory@.service` + `.timer` (every 2
   min, live copy in `~/.grayfactory/factory`) and `install.sh` (installs, never enables).
   Tests: `test_linux_host.py`. Dry pass of `main()` on linuxbox for Demo Game with
   every write stubbed: both lanes up, no errors, no writes (all issues `fx:backlog`).
5. **Plan review stage for GitHub projects:** after `local_plan`, Claude (a separate call)
   checks the plan against AGENTS.md and the card before the local build starts. Uses the
   existing arbiter-style JSON verdict.
   **Done:** `plan_github` (main loop, before the lanes, one `fx:plan` issue per pass):
   `owner:local` → `fx:plan-review`, Claude step plan (`local_plan`, Sonnet), then a separate
   read-only Claude session (`review_plan`, `plan_review_model`, default Opus) checks it
   against the issue, AGENTS.md and main and answers `approve` / `revise` (with a corrected
   plan) / `owner` (with the question). approve/revise → plan into the issue, `fx:ready`;
   owner → `fx:needs-owner`; Claude down or unreadable answer → back to `fx:plan`, retried
   next pass (nothing builds on an unreviewed plan). `owner:claude` → `fx:ready` with no step
   plan. A lane that gets an `fx:ready` issue with no plan runs the same plan + review first.
   The verdict is posted on the issue. The planner now gets the GitHub builder rule (not
   Appone's), and the arbiter and plan review find the Claude CLI off PATH. The factory
   works in its own clone (`~/.grayfactory/demogame/repo`, cloned by `main()`), never the
   owner's checkout. Tests: `test_plan_review.py`.
   Live run on DR-14 (M0-05 InputMap): Sonnet planned in 45 s (7 steps, gated on M0-03/M0-04
   being merged); Opus reviewed in 62 s and returned **revise**: the binding table had 21
   actions but the checks expected 23, so the build could never pass; it sent a corrected plan.
   Lesson for onboarding: seeded issues have no `Depends on:` lines, so the planner had to
   gate on missing work itself. Add dependencies before moving issues to `fx:plan`.
6. **Onboard Demo Game:** `projects/demogame.toml`, labels already seeded
   (59 issues, `fx:*` / `owner:*` / `gate:owner` / `m0…m6`), run one easy issue end to end.
   **Done:** fixes found while checking the review/merge half: GitHub projects get a
   generic adversarial review prompt (`github_prompt` + the project's `review_notes`;
   Appone's prompt unchanged), `pr_lint` skips its Appone PR-body rules (file checks
   stay), a merge closes the issue (`fx:merged`), lane PR bodies start with `Closes #n`,
   and `gate:owner` issues never auto-merge. `needs-owner` and `priority:*` labels added to
   the seeder. 44 `Depends on:` lines added to M0–M3 issues; F-04…F-09 closed (covered
   by steps 1–5). Timer enabled; first issue M0-03 (#12, owner:claude) moved to `fx:plan`.
   Tests: `test_github_review.py`.

## Already built for this (to port, from the throwaway `~/dev/factory` skeleton)

- `fx:*` label state machine with pick order and `Depends on: #n` handling (pure, tested).
- `seed` from a markdown task board (idempotent).
- Claude CLI discovery on Linux (the desktop app bundles it under
  `~/.config/Claude/claude-code/<ver>/<hash>/claude`).

## Decided questions

1. Where does the GitHub-backend instance run? **On linuxbox** (owner 2026-12-03), next to the local model and
   Godot. Its home is `~/.grayfactory/<project>`.
2. One supervisor or one per host? **One per host:** `supervise.py` (launchd, Mac) and `supervise_gh.py <project>`
   (systemd timer, every 15 min) (owner 2026-12-06: nothing may stay stuck).
3. Reviewer pool for Demo Game? **`reviewers = ["claude", "antigravity"]`:** cross-vendor; Antigravity reviews
   Claude builds (`projects/demogame.toml`).

## Status page (linuxbox)

`ghstatus.py` returns a read-only snapshot of a GitHub-backend project (timer, builders and
their logs, issues by `fx:*` stage, open PRs with their `factory/review` status, alarms, log
tail; GitHub calls cached 60 s). The linuxbox LLM dashboard (`~/llm/dashboard`, not in this
repo) shows it as the **Factory** tab at http://localhost:1234/dash/#factory via
`/dash/api/factory`, loading `~/.grayfactory/factory/ghstatus.py` and reloading it when it
changes. The Mac's `status.py` (port 3457) stays the page for Linear/Cyrus projects.

## Local first (owner, 2026-12-03)

"Most development done with opencode/local model as much as possible, truly." All Demo
Game issues except M0-03 (built by Claude before this decision) are `owner:local`. When a
local build fails, the plan was probably too coarse for the 27B model, so the factory
plans again before it gives up on the local model:

1. Attempt 1 builds from Claude's reviewed step plan.
2. No commit → `local_failed`: the plan is stripped, a "Local attempt failed (n)" section
   with the run's output and instructions to plan finer (one edit per step, exact code,
   exact lines, one check each; up to 15 steps) is added, and the issue goes back to
   `fx:plan`. The plan stage re-plans and Claude reviews the new plan. Attempt n+1.
3. After `local_attempts` (default 3) local tries: `escalate_to = "claude"` (default:
   Claude builds it, `owner:claude`) or `"owner"`.

Failed reviews: local fix rounds get a Claude fix plan from the findings (`local_fix_text`).
Claude builders may not `git push` or run `gh` (DR-12's Claude run pushed its own branch).
A missing run log no longer crashes the pass. Tests in `test_lanes.py`.


## Never stop (owner 2026-12-04)
- `promote_backlog` (each GitHub pass, before planning): when no issue in an active stage can move, the lowest
  milestone with `fx:backlog` work goes to `fx:plan` (Depends-on lines still order it). M1 ran dry at 22:47 and
  the factory sat idle until 05:37 because nothing moved M2 out of the backlog.
- A `gate:owner` issue whose dependencies are done goes to `fx:needs-owner` with a **Question:** note, so the
  dashboard inbox shows it. Approve closes the gate. Answer files the notes as a local-model fix issue and parks the
  gate in the backlog depending on that fix, so it comes back to the owner once the fix is merged.
