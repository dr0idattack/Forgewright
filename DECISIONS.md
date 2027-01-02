# Decisions

Newest first. Each entry says what changed, why, and how to undo it.

## 2027-01-01: the last side-lane fix round goes to the back of the queue
**Why:** a side lane with one slot takes fix rounds oldest PR first. One PR failed and hung round after round, so it
took the slot each time and a newer failed PR waited 44 minutes with no builder.
**Change:** `run_side` saves the issue of each fix round in `<job>_last_fix`; `fix_round_order` puts that issue last.
**Undo:** revert the PR; the state key is then unused.

## 2026-12-31: bounded fresh-session local self-review before PR push (`local_self_review`)
**Why:** Local open-weight builds often stop before verifying edge cases or missing tests, spending a cloud review round on defects the same local model can catch cleanly in a fresh session with zero cloud tokens.
**Change:** Added `lanes.should_self_review()` and `lanes.local_self_review_prompt()` (injecting pre-PR lint nudges only when findings exist) and wired `_start_local_self_review()` into `review._reap_side_job()` with a strict 1-pass cap (`job["self_reviewed"] = True`). Off by default; opt in per project/host via `local_self_review = true` (`FACTORY_LOCAL_SELF_REVIEW=1`), registered in `projectcfg.KNOWN`.
**Undo:** set `local_self_review = false` in `projects/<project>.toml` or revert the PR.

## 2026-12-31: builders wait for a test lock and push before they end
**Why:** in one lane, three Codex builder sessions in one day stopped a targeted test that waited for the shared
simulator lock (held by the main gate or another worktree), then ended with work uncommitted or unpushed and no PR.
Each one needed a rescue session; one issue needed two.
**What:** `PR_LINT_RULE` (sent to every builder) says a lock wait is normal and to wait in the foreground, and to
commit, push and open the PR with a failed or blocked check named, never to end with unsaved work.
**Undo:** remove the two sentences from `PR_LINT_RULE` and the test `test_builders_wait_for_a_test_lock_and_push_before_they_end`.

## 2026-12-29: a review's targeted tests go first for the simulator lock
**Why:** Five builders in one lane kept taking the simulator lock. A review waited 40 minutes for it three times, gave up each time, and its PR sat ready but unreviewed for over two hours.
**Change:** `targeted_runner` sets `SIM_LOCK_PRIORITY=1`, as the main gate does, so new builder runs hold back while a review waits.
**Undo:** remove `SIM_LOCK_PRIORITY` from `targeted_runner`.

## 2026-12-29: Projects panel sorts by activity and collapses 7-day inactive projects
**Why:** Static config order buried active lanes below idle ones and cluttered the Projects table with projects that had zero activity in 7 days.
**Change:** `mac/status.py` `project_table()` sorts rows by today's activity (reviews + PRs + issues done + uploads), then 7-day activity, then config order. Rows with zero 7-day activity render inside a collapsed `<tbody id="inactive-projects" hidden>` behind a toggle button whose state persists in `localStorage` across the 5-second page refresh.
**Undo:** revert the PR.

## 2026-12-29: keep Antigravity out of default general builds, last in review ties, and stop tag edits from busting the router cache
**Why:** Headless Antigravity builders share the owner's interactive quota pool and hung repeatedly on general builds, while tie-break reviews put Antigravity first and factory `[agent=...]` tag edits busted `st["router"]` and re-ran classification 2–3 times per card.
**Change:** Removed `"antigravity"` from `routing.DEFAULT_POOL` and `route_github_issue`'s default order (projects/issues can still opt in via `route_pool` or `[agent=antigravity]`). Moved `"antigravity"` behind `"codex"` and `"claude"` in `review.REVIEWERS`. Updated `review.issue_label()` to hash and classify `spec_text(desc)` so factory tags, Linear bracket escapes, and dispatch rules do not invalidate the router cache.
**Undo:** restore `"antigravity"` to `DEFAULT_POOL` / `REVIEWERS` and hash raw `desc` in `issue_label()`.

## 2026-12-29: the status page's Project panel covers every project
**Why:** The panel read only the primary project's log, state, PRs and store app. The Main gate and Reviews today tiles did too. "Issues done" counted the whole Linear team, in every lane.
**Change:** A table has one row per repo in `FACTORY_REPORT_REPOS`. `FACTORY_SUPERVISE_REPOS` gives each repo's state file, and the new `FACTORY_ASC_APPS` gives its store app. The Main gate tile shows the worst state and names its projects. `done_this_week` asks for the lane's project only. A value that cannot be read shows "?", not 0.
**Undo:** revert the PR.

## 2026-12-29: a state key that a review job removes is removed from the lane state
**Why:** A job's quota probe removed `agy_down_until`. The merge of its result wrote `None`, and `None > now` then stopped the Linear step and the heal step of each later pass in that lane.
**Change:** `review_job` lists the keys it removed, and `review_job_step` deletes them. A value that the pass set while the job ran stays.
**Undo:** remove `removed` from both functions.

## 2026-12-29: a repo script's own timeout in line for the lock is no turn
**Why:** A repo's test script has `timeout 1200` around `xcodebuild`. It ended with exit 124 while the run waited behind a main gate, and the builder got a fix round for code that no test had run.
**Change:** `run_check` treats exit 124 as it treats `lockf`'s exit 75: a lock message and no started test means "no turn", and the review tries again later.
**Undo:** remove `TIMEOUT_GAVE_UP`.

## 2026-12-28: a session that waits for the test lock is not hung
**Why:** On a busy Mac a Claude session waited 45 minutes with its test in the background. It logged nothing, so `stop_hung` killed it and its test lost its place in line.
**Change:** `stop_hung` skips a session with a `lockf` in its worktree, as `stop_idle_opencode` does. `lockf` and `xcodebuild` have their own time limits, so a real hang still ends.
**Undo:** remove `busy` from `stop_hung`.

## 2026-12-28: the local model tries medium code cards (`local_medium`)
**Why:** The owner finds the local model good when the work is planned well, and it is free. Only easy cards went to it, and most code cards are medium.
**Change:** With `FACTORY_LOCAL_MEDIUM=1` or `local_medium`, Linear `dispatch()` gives one medium code card at a time per project to the local model. Claude writes the step plan first; no plan means no local build. Urgent, tagged, title-only, art, sound and hard cards keep their builder. A card in the trial carries `[trial=local-medium]`; a failed review or a crash sends it to Claude. Off by default.
**Undo:** remove the setting.

## 2026-12-23: move GitHub issue to `fx:needs-owner` when a passing PR cannot auto-merge
**Why:** When a passing PR touched audio or risky files (or had a no-auto-merge spec), `review()` labeled the PR `needs-owner` via `ask_owner()` but left the GitHub issue in `fx:review`. The supervisor then woke after 3 hours thinking the card was stuck in review, and the owner push never fired. The same gap existed when a hung review job escalated to the owner.
**Change:** Call `set_state(iss["id"], "fx:needs-owner")` in `review()` before `ask_owner()` on non-auto-mergeable passes, and `set_state(key, "fx:needs-owner")` in `review_job_step()` when hung reviews escalate to the owner. No-op on Linear (`TRACKER` is `None`).
**Undo:** remove those two `set_state(..., "fx:needs-owner")` calls in `review.py`.

## 2026-12-23: configurable `classifier` chain (FW-157)
**Why:** Projects using Antigravity or Gemini API should be able to classify issues without burning Claude Haiku quota.
**Change:** Added `classifier` to `projectcfg.KNOWN` (default `""`, preserving `decide,haiku,local,keywords`). Accepts a single entry or comma-separated chain of `decide`, `gemini-api[:model]` (default `gemini-2.5-flash-lite`, structured JSON, key stripped/validated and errors logged as type + HTTP status only), `agy[:model]` (default `gemini-helium`), `haiku`, `local`, and `keywords`.
**Undo:** remove `classifier` from `projectcfg.KNOWN` and restore the fixed loop in `review.classify_issue`.

## 2026-12-23: `agy_auto_model` picks the model for borrowed Claude cards (FW-154)
**Why:** `borrow_from_claude` pinned `gemini-4-neon` on every borrowed card, spending Neon quota on easy/medium work
Helium handles.
**Change:** with `agy_auto_model` on, borrowing adds no model pin, and `lane_model` ignores Claude model tags so they
neither skip the difficulty label nor reach `agy`. Off (default): the Neon pin stays.
**Undo:** make `neon` in `borrow_from_claude` unconditional and remove `CLAUDE_MODEL_TAG`.

## 2026-12-23: re-review fixes for specialist routing, leading-tag retag, and tuple-tier normalization

**Why:** Adversarial re-review of #148 caught two majors (body-wide `[agent=]` replacement could mutate quoted prose; `route_specialists = { sound = "codex" }` was still sent through `balance()`) plus tuple-tier edge cases, silent bad-JSON env parsing, `route_pool` backend mismatch, and `*.toml.example` coverage.
**Change:** Scoped `plan_github` retag to leading routing tags on newly auto-routed cards only; added `routing.is_specialist()` so `codex` specialists skip `balance()` on both Linear and GitHub; normalized all tuple-vendor tier overrides (1-element lists, new keys) to 2-tuples; warned on invalid JSON env vars; aligned `route_pool` restriction across backends; added `projects/*.toml.example` to `test_projectcfg.py`.
**Undo:** revert the PR.

## 2026-12-23: fixes from Claude Sonnet adversarial review of PRs #142–#147

**Why:** Cross-vendor adversarial review caught real edge cases: `projects/demoapp.toml` hijacked `ghdash` default project discovery, `route_github_issue` ignored `route_specialists`/`route_pool` and kept stale `[agent=]` tags, string `tiers` overrides for tuple-typed vendors (`antigravity`/`grok`) corrupted `AGY_MODEL`, env-var strings crashed `.items()` / split into characters, and `head.py` replaced `{mode}` inside `{prompt}`.
**Change:** Renamed template to `projects/demoapp.toml.example` so `ghstatus.projects()` does not pick it up; wired `specialists`/`pool` and stale `[agent=]` replacement into `plan_github`/`route_github_issue`; preserved default effort on string `tiers` overrides for tuple-typed vendors; added `parse_dict_setting`/`parse_list_setting` + `canonical_vendor` alias mapping for env/TOML parity; replaced `{mode}` before `{prompt}` in `head.py`.
**Undo:** revert the PR.

## 2026-12-23: config-driven `head` (`cmd:<command>`), `tiers`, `vendor_caps`, `route_pool` and `route_specialists`

**Why:** External users and future model switches (Codex-only, Claude-only, OpenCode-only, or a new CLI) should not require editing Python in `head.py`, `routing.py`, or `review.py`.
**Change:** Added generic `head = "cmd:<command>"` support in `head.py` (using `shlex.split`, with optional `{prompt}` and `{mode}` placeholders and stdin fallback). Added 4 opt-in `projectcfg.KNOWN` keys (`tiers`, `vendor_caps`, `route_pool`, `route_specialists`) that deep-merge over current defaults in `review.py` / `routing.py`, leaving all Mac/Linear and `demogame.toml` defaults unchanged when unset.
**Undo:** remove `cmd:` from `head.py` and the 4 keys from `projectcfg.py`, `routing.py`, and `review.py`.

## 2026-12-23: flag hidden scratch directories in `pr_lint.py` and cap scratch spam

**Why:** Builders comparing branches occasionally commit hidden scratch directories (`.bench_main/`, `.baseline/`, `.worktree/`, `.tmp/`, `.godot/`). `pr_lint.py` missed non-`.log` files in those directories (spending a full LLM review round) and emitted hundreds of duplicate blocker lines when a scratch directory held hundreds of `.log` files.
**Change:** Extended `SCRATCH` in `pr_lint.py` to match `\.(?:bench|baseline|worktree|tmp|godot)[^/]*/` (leaving `.github/`, `.vscode/`, etc. untouched) and capped per-file scratch findings at `MAX_SCRATCH_FINDINGS = 10` with a single summary line for any remainder.
**Undo:** revert the `SCRATCH` regex and `MAX_SCRATCH_FINDINGS` cap in `pr_lint.py`.

## 2026-12-22: shared `prompts.py` and backend capability helpers (Stage 3)

**Why:** Builder/fix prompts, PR report extraction, leftover commit messages, and `BLOCKED:` parsing duplicated backend branching inside `review.py`.
**Change:** Extracted pure, zero-global-state `prompts.py` (`capabilities`, `builder_prompt`, `agy_fix_text`, `leftover_message`, `whole_report`, `report_only_fix_ready`, `blocked_reason`) and delegated `review.py` to it. Keeps `gh_issues.py` label/comment/owner-answer semantics and Mac/Linear defaults unchanged.
**Undo:** inline `prompts.py` back into `review.py`.

## 2026-12-22: shared `lanes.py` work-channel registry and lifecycle (Stage 2)

**Why:** Linear (`LINEAR_LANES`) and GitHub (`GITHUB_LANES`) duplicated lane registry construction, multi-slot job state helpers, round/finish decisions, and no-commit escalation branches inside `review.py`.
**Change:** Extracted pure, zero-global-state `lanes.py` (`build_lanes`, `lane_concurrency`, `lane_jobs`, `set_lane_jobs`, `active_lane_keys`, `fix_status`, `needs_agy_fix`, `body_fix_ready`, `agy_round_due`, `agy_finish_action`, `agy_elsewhere`, `agy_hung`, `agy_retry_due`, and `no_commit_escalation`) and delegated `review.py` to it. Preserves the `st[J]` + `st[f"{J}_extra"]` invariant for `ghstatus`/`report`/`supervise_gh` and keeps all Mac/Linear and `demogame.toml` defaults unchanged.
**Undo:** inline `lanes.py` back into `review.py`.

## 2026-12-22: shared `routing.py` across Linear and GitHub backends (Stage 1)

**Why:** Linear (Mac) and GitHub (linuxbox) duplicated or diverged on routing: Linear ran `classify_issue` -> `route_agent` -> `balance` -> `agent_config`, while GitHub's `plan_github` defaulted every untagged issue straight to `owner:local`.
**Change:** Extracted pure, zero-global-state `routing.py` (`is_planning_task`, `task_tier`, `agent_config`, `parse_label`, `no_opencode`, `route_agent`, `balance` with optional `pool`, and `route_github_issue`). `review.py` delegates to `routing.py` with identical Linear/Mac defaults. Added opt-in `auto_route` (`projectcfg.KNOWN`, default `false`): when enabled on a GitHub project, untagged `fx:plan` issues route through `routing.route_github_issue` onto the project's enabled healthy lanes (`owner:agy`, `owner:local`, `owner:claude`) instead of always falling into `owner:local`.
**Undo:** remove `auto_route` and inline `routing.py` back into `review.py`.

## 2026-12-22: configurable `lane_concurrency` and `agy_auto_model` on GitHub lanes

**Why:** To align linuxbox (GitHub) lane sizing and Antigravity model routing with the Mac (`silversurfer`: 2 Antigravity slots, 2 OpenCode slots, Neon for hard/plan/art, Helium for easy/medium execution) without changing Mac/Linear or unconfigured project defaults.
**Change:** Added two opt-in `projects/<project>.toml` settings (`projectcfg.KNOWN`): `lane_concurrency` (dict of per-lane concurrent build slots on GitHub, stored with slot 0 in `st[J]` and overflow slots in `st[f"{J}_extra"]` to keep external readers backward-compatible; `ghstatus.lanes()` reports extra slots as `Name #2`, etc.; `promote_idle_lanes` promotes when active cards `< lane_concurrency(lane)`) and `agy_auto_model` (boolean; routes GitHub Antigravity cards through `label_for` + `agent_config("antigravity", ...)` for Neon vs Helium, still honoring `[model=gemini-...]` overrides and `agy_live_model` quota fallback).
**Undo:** remove `lane_concurrency` and `agy_auto_model` from `projectcfg.py`, `projects/demogame.toml`, `github/ghstatus.py`, and `review.py`.

## 2026-12-22: extract `--` test flags in follow-up acceptance and refresh PR body on clean 0-commit fix rounds

**Why:** On `dungeonring#941` (`PR #943`), the arbiter follow-up wrote `Run --picktest and --t book.` without backticks, so `followup_acceptance()` produced no `## Acceptance` block and the factory skipped both checks. When read-only review failed for missing factory logs, both Glimmer and Claude confirmed no code change was needed and printed fresh `BEGIN/END PR REPORT` blocks with 0 commits, which `run_side()` discarded and escalated.
**Change:** `followup_acceptance()` in `review.py` now extracts `--` test flags and project aliases (both backticked and plain) into `## Acceptance` when `"--"` is in `ACCEPTANCE_ALIASES`. In `run_side()`, when a GitHub fix round makes 0 commits but outputs a complete, unblocked `BEGIN/END PR REPORT`, `report_only_fix_ready()` refreshes the PR body + factory checks (`agy_refresh_pr`), resets `factory/review` status to `pending`, and marks the PR ready for re-review at most once per head SHA (`st["body_refreshed"]`).
**Undo:** revert `followup_acceptance()`, `report_only_fix_ready()`, and the `run_side()` elif branch in `review.py`.

## 2026-12-22: configurable `promote_idle_lanes` and `borrow_from_claude` for GitHub lane utilization

**Why:** At milestone tails (e.g. `dungeonring` M6 → M7), `OpenCode` and `Antigravity` sat idle while the remaining M6 cards queued single-file on the 1 `Claude` slot and `promote_backlog` held back unblocked M7 `owner:local` cards.
**Change:** Added two opt-in `projects/<project>.toml` settings (registered in `projectcfg.KNOWN`, default off so Mac/Linear and existing defaults stay unchanged): `promote_idle_lanes` (boolean; promotes unblocked next-milestone cards for any GitHub lane with zero active unblocked work) and `borrow_from_claude` (daily cap; lets an idle `Antigravity` lane borrow queued non-pinned `owner:claude` `fx:ready` cards onto `gemini-4-neon` while Claude is busy).
**Undo:** remove `promote_idle_lanes` and `borrow_from_claude` from `projectcfg.py`, `projects/demogame.toml`, and `review.py`.

## 2026-12-22: clear `supervise_gh` problem throttle once a problem resolves

**Why:** `dungeonring#877` woke the supervisor at `10:53`, returned to `fx:ready` → `fx:building`, merged PR #944 at `12:26`, and re-entered `fx:needs-owner` (`Refs #877`). Because `new_problems()` kept `#877`'s `10:53` timestamp in `seen` for `REWAKE` (3 hours) even after `#877` had left `fx:needs-owner`, the `12:41` supervisor tick skipped `#877` and would have pushed the owner's phone at `13:27` without the supervisor ever reviewing the new transition.
**Change:** `new_problems()` in `github/supervise_gh.py` drops non-metadata keys (`SEEN_META = {"retro", "tick", "resumed", "owner-list"}`) from `seen` when they are absent from the current tick's `problems`.
**Undo:** remove `SEEN_META` and the `for k in list(seen)` cleanup from `new_problems()` in `github/supervise_gh.py`.

## 2026-12-22: move merged `Refs #n` / `BLOCKED:` GitHub issues out of `fx:review`

**Why:** When a GitHub PR with `Refs #n` or `BLOCKED:` (e.g. `dungeonring#861` / PR #924 and `dungeonring#923` / PR #936, where builders noted pre-existing baseline failures) passed review and merged, `merge()` kept the issue open in `fx:review` with no open PR for `STAGE_STUCK` (3 hours), holding up dependent `fx:backlog` cards (`#864`, `#868`, `#869`) and milestone promotion.
**Change:** When `merge()` merges a PR on `TRACKER` (`BACKEND == "github"`) and `pr_closes_issue(number)` is `False`, it transitions the issue to `fx:needs-owner` (without `owner:human`), so `supervise_gh.py` evaluates and closes or re-queues it on its next 15-minute tick instead of waiting 3 hours in `fx:review`.
**Undo:** remove `if r.returncode == 0 and TRACKER: set_state(issue_id, "fx:needs-owner")` from `merge()` in `review.py`.

## 2026-12-22: assign a builder lane when an `owner:human` card returns to `fx:plan`

**Why:** PR #125 removed `owner:human` on dashboard answers, leaving human-only cards (such as `dungeonring#636`, where the owner answered "have antigravity Neon resolve") in `fx:plan` with no `owner:*` builder label, so `plan_github` skipped them forever, GitHub lanes ignored `model=` tags, and `owner_held` still blocked `"Human playtest ..."` titles even after a binding `## Owner answer (` cleared `owner:human`.
**Change:** `answer_routing` / `to_plan` in `github/ghstatus.py` assigns the requested builder (`owner:agy` + `[model=gemini-4-neon]`/`[model=gemini-helium]`, `owner:claude` + `[model=...]`, or `owner:local` by default when no builder `owner:*` label is present). `plan_github` in `review.py` defaults orphaned `fx:plan` issues without `owner:human` or `gate:owner` to `owner:local`, `lane_model` honors vendor-matching `model=` tags on GitHub lanes, and `owner_held` releases title-based `human playtest`/`decide`/`device` holds on `BACKEND == "github"` once a binding `## Owner answer (` is recorded and `owner:human` is cleared.
**Undo:** revert `answer_routing` in `github/ghstatus.py` and the `plan_github` / `lane_model` / `owner_held` changes in `review.py`.

## 2026-12-22: use Helium for easy/medium Antigravity execution and Neon for hard execution and planning

**Why:** Owner wants Helium to handle easy and medium execution while reserving Neon for hard execution and medium/hard planning.
**Change:** Set `TIERS["antigravity"]["exec"]` and `"easy"` to `("gemini-helium", "medium")` and `"plan"` to `("gemini-4-neon", "medium")`. In `agent_config()`, keep `tier = "plan"` for Antigravity planning tasks even when `difficulty == "medium"`, and toggle `agy_other()` between `exec` (Helium) and `plan` (Neon).
**Undo:** set `TIERS["antigravity"]["exec"]` back to `("gemini-4-neon", "medium")` and remove the `agent == "antigravity"` planning guard in `agent_config()`.

## 2026-12-22: favor expanded Antigravity Neon capacity across routing, tiers, concurrency, and head.py

**Why:** Antigravity Neon has expanded capacity compared to Claude's tighter weekly limit.
**Change:** Added `antigravity[:model]` (default `gemini-4-neon`) to `head.py`. Set `TIERS["antigravity"]["exec"]` to `("gemini-4-neon", "medium")` with `easy` on `gemini-helium` (and `agy_other` toggling Neon <-> Helium). Put `antigravity` first in `balance()`, routed `design` issues to `antigravity`, updated `VENDOR_CAPS` to `claude: 2, antigravity: 2`, and added load-gated `agy_concurrency()` (2 when 5-min load < 25, else 1) in `agy_elsewhere` / `run_side`.
**Undo:** revert `head.py` and the `TIERS`/`route_agent`/`balance`/`VENDOR_CAPS`/`agy_concurrency` changes in `review.py`.

## 2026-12-22: inject builder lessons into Linear dispatch and pre-lint side-lane PRs

**Why:** Linear builders only saw `docs/lessons.md` if they remembered to read it, and side-lane PRs (Antigravity/OpenCode) opened ready without a `pr_lint` gate, wasting review rounds on mechanical findings.
**Change:** `dispatch_rules` in `review.py` appends role-filtered builder lessons (`lessons_text(("builder",), ...)`) when `lessons_file` is set. `side_pre_lint` checks new side-lane PRs before creation and opens them as `--draft` with findings when non-paperwork blockers exist.
**Undo:** restore `DISPATCH_RULES` in `dispatch()` and remove `side_pre_lint` from `run_side()`.

## 2026-12-22: extract leases.py and gate_logic.py from review.py

**Why:** `review.py` grew past 6,700 lines, making changes slower and riskier to test. Starting an incremental split with pure, zero-global-state modules keeps existing entrypoints and tests intact.
**Change:** Extracted `leases.py` (atomic per-issue leases and `sync_agent_tags`) and `gate_logic.py` (`gate_superseded`, `testflight_due`, `needs_prebuild_plan`) with unit tests in `tests/test_modules.py`; `review.py` imports and delegates to both modules.
**Undo:** inline `leases.py` and `gate_logic.py` back into `review.py` and delete those two files plus `tests/test_modules.py`.

## 2026-12-22: add optional pre-build plan gate for under-specified medium/hard Linear tickets

**Why:** Under-specified Linear tickets went straight to builders without file paths or Acceptance criteria, causing dead sessions and extra fix rounds.
**Change:** Added `needs_prebuild_plan` and optional `prebuild_plan` (`FACTORY_PREBUILD_PLAN=1`, off by default) in `review.py` `dispatch()`. When enabled, medium and hard tickets missing both file hints and an `## Acceptance` section get a `local_plan` step plan before dispatch. Local-model planning is unchanged.
**Undo:** remove `needs_prebuild_plan` and restore `is_local_model(cfg.get("model")) and PLAN_MARK not in desc` in `dispatch()`.

## 2026-12-22: add Owner Inbox approve-and-merge to Mac status and optional post-gate TestFlight stage

**Why:** `needs-owner` PRs were tied for the #1 supervisor wake cause on Mac, and TestFlight uploads depended on a manual chat watch instead of running natively after a green main gate.
**Change:** Added a token-protected `Needs you` Owner Inbox (`owner_inbox_prs`, `run_inbox_action`, `POST /action`) to `mac/status.py` for 1-click squash-merge of `needs-owner` PRs. Added optional `post_gate_testflight` (`testflight_due`, `trigger_testflight`, off by default, 4 h cooldown, skips doc-only commits) to `review.py` `main_gate`.
**Undo:** remove `owner_inbox_prs`/`run_inbox_action`/`do_POST` from `mac/status.py`, and remove `trigger_testflight` from `review.py`.

## 2026-12-22: add atomic per-issue session leases and sync agent/model tags on fix rounds

**Why:** Overlapping passes or heals could wake duplicate sessions for the same issue, and comment-only `[agent=]`/`[model=]` overrides were ignored by Cyrus because Cyrus reads tags from the issue description.
**Change:** Added atomic per-issue leases (`claim_lease`, `lease_active`, `LEASE_DIR`) and `sync_agent_tags` in `review.py`, and synced fix-round agent/model tags into the issue description before posting the wake comment.
**Undo:** remove `claim_lease`/`lease_active`/`sync_agent_tags` and the `sync_agent_tags` call in `review()`.

## 2026-12-22: prioritize main gates on the Xcode lock and coalesce early main-gate runs

**Why:** Main gates set `SIM_LOCK_PRIORITY=1`, but `mac/xcodebuild` ignored it, so builders queued ahead of main gates and caused repeated load waits. Also, rapid consecutive merges ran two full gates back-to-back.
**Change:** `mac/xcodebuild` uses `${lock}.prio` so callers with `SIM_LOCK_PRIORITY=1` hold priority while waiting and running, and normal builders yield until `.prio` is free. `main_gate` in `review.py` (`gate_superseded`) stops a gate that started under `GATE_COALESCE_WINDOW` (300 s) when a newer `origin/main` lands so both merges gate together.
**Undo:** remove the `.prio` logic from `mac/xcodebuild` and set `GATE_COALESCE_WINDOW` to 0.

## 2026-12-22: track per-reviewer verdicts and show 7-day review health on Mac status

**Why:** Mac lanes recorded review fail kinds in `state*.json`, but neither the status page nor the daily retro showed per-reviewer fail rates or top fail kinds across lanes.
**Change:** `record_review` in `review.py` also records `[ts, reviewer, builder, verdict, kinds]` in `reviewer_verdicts` (4-week window). `mac/status.py` adds a 7-day `Health 7d` line (`review_health`) to the Project card, and `mac/supervise.py` appends `reviewer_lines` to the daily retro prompt.
**Undo:** remove `reviewer_verdicts` from `record_review`, `review_health` from `mac/status.py`, and `reviewer_lines` from `mac/supervise.py`.

## 2026-12-22: run targeted tests alongside checklist pre-check findings and strip side-lane attribution

**Why:** PRs missing an Acceptance checklist skipped `self_check`, so the builder got a fix round for paperwork first and learned about failing tests only on a second round. Also, side-lane summaries with attribution lines tripped the pre-check.
**Change:** `self_check` in `review.py` also runs targeted tests when the only non-paperwork findings match `CHECKLIST_FINDING` and returns both test failures and the checklist finding in one round. `agy_pr_text` strips lines that match `pr_lint.ATTRIBUTION`.
**Undo:** remove `CHECKLIST_FINDING` from `self_check` and remove the `pr_lint.ATTRIBUTION` filter from `agy_pr_text`.

## 2026-12-22: one builder per branch, and "Real-device" waits for the owner

**Why:** a Claude session merged main into a PR branch, and Antigravity started the same merge 45 s later. Also, a follow-up
"Real-device check ..." went to an agent, who has no phone and could only write a document.
**Change:** `run_side` in `review.py` skips a PR whose issue has a live session (Linear backend); the round stays due.
`owner_held` also reads "real-device" with a hyphen.
**Undo:** remove `session_running` from `run_side`, and the hyphen from the pattern.

## 2026-12-22: a failed check shows the lines that failed

**Why:** a report showed only the last 15 lines. When the failing tests ran first, those lines were all passed tests, and the
builder and the arbiter had to guess the cause.
**Change:** `run_check` in `review.py` puts up to 4 earlier failing lines (`FAILED_LINE`) before the tail.
**Undo:** remove `FAILED_LINE`.

## 2026-12-22: a lock that gave up is no test failure

**Why:** a targeted run waited 40 min for the simulator lock. Then `lockf` stopped with exit 75, before the factory's own
limit. The review counted that as a failed test and the builder got a fix round with nothing to fix.
**Change:** `run_check` in `review.py` gives `NO_TURN` for exit 75 when the output shows only the wait. The review then sets
an error status and tries again, as it does for its own time limit.
**Undo:** remove `LOCKF_GAVE_UP`.

## 2026-12-21: a main gate's time limit leaves out the wait for a lock

**Why:** all projects share one Xcode lock. Main gates waited 24 and 36 min for it inside their own limit, and one gave up
after 60 min with green tests so far. Then the full gate starts again and loads the Mac once more.
**Change:** `main_gate_command` in `review.py` adds `GATE_LOCK_WAIT` (2400 s, the longest lock wait) to the project's
`timeout N`. `GATE_GIVE_UP` is 6300 s, not 3600.
**Note:** a priority mark for the Jukedrops simulator lock was tried and dropped: `lockf` already serves in order.
**Undo:** set `GATE_LOCK_WAIT` to 0.

## 2026-12-21: a filtered `swift test` stops after 20 minutes

**Why:** a builder ran `--filter LevelDecodeTests`, in which one test played 200 games on every level in a debug build. It
used 5 cores for 60 min. The load stayed above 40, so the main gates of three projects waited for 45 min and more.
**Change:** `mac/swift`: a filtered run whose filter names no solver or probe test stops after `SWIFT_QUICK_SECONDS`
(1200), not 3600, and says at its start what a long test needs. Runs of the factory gate are not affected.
The limit did not reach the test itself: SwiftPM starts `xctest` in its own process group, so it ran on after `timeout`
stopped `swift test`. `watchdog` in `review.py` now stops an `xctest` whose parent is gone (`orphan_tests`).
**Undo:** set `SWIFT_QUICK_SECONDS` to 3600; remove `orphan_tests`.

## 2026-12-21: an older OpenCode session in the same worktree is a duplicate too

**Why:** each heal of one issue queued a new session. Three OpenCode sessions and one Claude session then worked in one
folder and held all 4 slots for an hour while 12 starts waited. The duplicate check saw only Claude processes.
**Change:** `agent_session_procs` in `review.py` (was `claude_session_procs`) also lists the OpenCode sessions that Cyrus
starts, so only the newest session of an issue stays. The check for parked or closed issues uses the same list.
**Undo:** remove the OpenCode part of `AGENT_SESSION`.

## 2026-12-21: a wait for the test lock is not idle, and not a failed test

**Why:** on a busy Mac a test can wait 30 min or more for the simulator or Xcode lock. The idle check stopped one
OpenCode builder three times during such a wait. The factory's own targeted test run hit its time limit in the same
line, and the builder got a fix round for it.
**Change:** `stop_idle_opencode` in `review.py`: a `lockf` process in the worktree starts the idle clock again.
`self_check`: a run that only waited for a lock, with no test started, gives the review an error status, which retries.
A run that started its tests and then hung is still a failure, and its text now shows the real time limit.
**Later the same day:** `SELF_CHECK_TIMEOUT` is 4200 s, not 1800: the longest lock wait (2400 s) plus 1800 s to build
and run. A Raindoku PR failed at 1800 s with every finished test green, because the wait used most of that time.
**Undo:** remove the `busy` set and `NO_TURN`; set the limit back to 1800.

## 2026-12-21: the PR list of a pass does not ask for commits

**Why:** all lanes of one GitHub account share 5000 GraphQL points per hour, and passes failed with "API rate limit
already exceeded" in the last minutes before the reset. The open-PR list with `commits` cost 31 points per pass; without
it, 1. Only the check for a draft that its agent forgot to mark ready used the commits.
**Change:** the list has no `commits`. `forgotten_draft` in `review.py` reads the head commit's date with one REST call,
and only for a draft that every other rule lets through. An unknown date still readies nothing.
**Note:** `gh api rate_limit` can show another counter. Read the real one with
`gh api graphql -f query='{rateLimit{used resetAt}}'`.
**Undo:** add `commits` to the list in `review.py` and take the newest `committedDate` in `commit_age`.

## 2026-12-21: the gap between two reviews is not an idle lane

**Why:** the supervise check saw a busy lane only by a process in a review worktree. It ran seconds after a new review
job started, before that job had a worktree, and woke a supervisor for a healthy PR queued for 53 min.
**Change:** `reviewed_lately` in `mac/supervise.py`: a review line in the lane's log in the last 15 min also counts as a
moving queue. The 2 h limit stays, so a starved PR still wakes a supervisor.
**Undo:** pass no `moving` to `find_problems`.

## 2026-12-21: an idle lane gets no daily retro

**Why:** a lane with no work since 15 Dec still woke Claude each day, and each retro ended with "no change".
**Change:** `run_retro` in `mac/supervise.py` first checks the last 2 days. No PR touched and only housekeeping lines in
the lane's review log: it logs "daily retro skipped" and starts no agent. A failed check or an unknown line runs the
retro as before. It does not see an issue comment in a lane with no PR or factory work.
**Undo:** remove the `idle` check in `run_retro`.

## 2026-12-15: the factory runs the targeted tests itself when the pre-check finds only PR-body paperwork

**Why:** on 14-15 Dec, 7 of 10 first fails were the pre-check, almost all PR-report paperwork (no head SHA, stale
SHA, "pending", no test result, no `-warnings-as-errors`). Each sent a fix round: a new builder session of 10-35 min.
**Change:** `self_check` in `review.py`. When every pre-check finding is paperwork (`PAPERWORK`), the factory runs the
new test classes of the diff at the head in the review worktree (`swift test --package-path <pkg> -c release
-Xswiftc -enable-testing -Xswiftc -warnings-as-errors --filter <classes>`; `npm ci && npm test -- <changed test
files>`), 20 min limit, never a simulator. It writes the results into the PR body's `## Acceptance (run by the
factory at <sha>)` section, lints again and goes on to the LLM review. A failing test sends the fix round with its
output. Any other finding, or no test the factory can run (an app test, no new test class), fails as before.
**Undo:** in `review()`, call `pre_check(...) + found["block"]` directly again instead of `self_check(...)`.

## 2026-12-15: restart a hung Mail.app, at most once an hour

**Why:** Mail.app hung ("AppleEvent timed out (-1712)"), and every factory mail failed: done mails, needs-owner
mails and the daily report.
**Change:** `report.mail_app_send` tries the send twice. When both time out, a short probe (`count of outgoing
messages`, 20 s) checks Mail. When the probe also times out, it stops Mail (`pkill`, then `pkill -9`), opens it in
the background (`open -g -a Mail`), logs `heal: restarted hung Mail` and sends again. The last restart time is in
`~/.cyrus/factory/mail-restart`; a second hang within the hour gets no restart.
**Undo:** call `subprocess.run(cmd, check=True, timeout=300)` in `send` again and delete `mail_app_send`.

## 2026-12-14: no "all done" mail when only docs changed

**Why:** a lessons-file commit sent "all done, ask Claude for a TestFlight build" twice in one day (two lanes). The
owner asked for TestFlight, and the app had not changed.
**Change:** `done_mail` skips the mail (and moves the marker on) when every path changed since the last notice is
under `docs/` or `.factory/`, or ends in `.md`.
**Undo:** remove the `app_changed` check in `done_mail`.

## 2026-12-14: the retro learns from every failure, and shares lessons across lanes

**Why:** the owner asked the factory to learn more. The retro read only failed reviews. A night's real failures
were elsewhere: main went red twice from the same stale test, a builder could not read a file outside its
worktree, and a leftover process blocked a review. The supervisor fixed each by hand; nothing learned from it.
**Change:** the daily retro also reads red-main events and the PRs that broke main, `heal:` lines, builder
sessions that ended with no PR or a permission denial, supervisor fixes, and owner comments. A red main, a stuck
builder and an owner correction are lessons the first time. A lesson that fits other lanes goes into their lessons
files too; a factory lesson goes into code.
Undo: revert the RETRO prompt in `mac/supervise.py` and its test in `tests/test_mac_learning.py`.

## 2026-12-10: the blueprint PDF lives in docs/

**Why:** the owner shares Forgewright (the public copy, made by `make_public.py`) with people who want to build
their own. `docs/Forgewright-blueprint.pdf` is `how-it-works.md` + `setup.md` as one file, names already removed.
**Change:** when either doc changes, render the PDF again (Mermaid diagrams, Chromium print), then sync Forgewright.
Undo: delete the PDF and its links in README and how-it-works.

## 2026-12-10: tests never queue or send owner mail

**Why:** `mail-queue.json` was committed by mistake. `test_lanes.py` loads fresh copies of `review.py` without the
mail guard `test_review.py` has; a Claude-lane test raised a "claude CLI is broken" alarm that queued real mail
(and with `FACTORY_SMTP_PASSWORD` set, would have sent it).
**Change:** `load_review` replaces `deliver` with a guard. `mail-queue.json` is untracked and ignored.
Undo: remove the `mod.deliver` line in `test_lanes.py`.

## 2026-12-10: the head model is a setting

**Why:** the owner asked whether a model other than Claude can be the head. The planner, plan checker, arbiter
and supervisor called the Claude CLI directly.
**Change:** `head.py` builds the call. Set `head` in `projects/<p>.toml` (`FACTORY_HEAD` for the Mac supervisor):
`claude` (default, calls unchanged), `codex[:model]` (read-only sandbox, full access for the supervisor) or
`opencode:<model>` (no read-only switch; the read-only jobs run in throwaway worktrees). Not covered: the
Claude builder lane and the Claude fallback for out-of-quota lanes.
Undo: remove `head` from the project file.

## 2026-12-08: an owner round does not go to an OpenCode model that is down

**Why:** appthree PR #107: OpenCode Go hit its monthly limit. The owner's PR comment was relayed to the OpenCode
builder, both sessions died in 30 s, and the PR sat as needs-owner. `retry_limited` had no OpenCode branch, so it
would have sent "the limit has reset" to the same builder each hour.
**Change:** `opencode_out(st, desc, now)` (builder is OpenCode and its model is in `model_down`). `relay_pr_comments`
and `retry_limited` then retag the issue to Claude; `retry_limited` does not wait the hour in that case.
Undo: remove the two `opencode_out` calls.

## 2026-12-07: dashboard dots only for bad states

**Change:** `status.py` shows a dot only when a service is down (`service_pill`) or a builder is out (`builder_dot`, a hidden slot otherwise). Agent cards and test runs have no pulsing dot. The "Tests running" heading hides when nothing runs (`tests_heading`).

**Why:** owner adopted the "LLM UI Smells" list (https://gist.github.com/birep/bb865b2799d3f86d55fde62d7911afbb), smell 3: badges and dots are for exceptional states, never for normal "on".

**Undo:** revert 06c1c85 and the follow-up blank-slot commit.

## 2026-12-07: use the OpenCode Go quota first

**Change:** `balance()` sends ties to opencode first (`TIERS["opencode"]["exec"]`, Kimi K3.1 Pro on OpenCode Go), then codex, then antigravity. The caller gates this on the Kimi model being up (`check_model(st, oc_exec_model())`), not on any OpenCode model. `VENDOR_CAPS["opencode"]` is 2, so a Kimi job runs beside a linuxbox job. `dispatch()` sets `i["description"]` after a Cyrus pick, so `agent_loads()` counts it in the same pass.

**Why:** owner: "I want to use my Go quota, don't want to waste it." Over 7 days Kimi got 8 builds and linuxbox 19, because balanced work went to Antigravity first while Codex was out, and one opencode slot was shared.

**Watch:** Go quota use, and Kimi first-review pass rate (5/7 at the change).

**Undo:** put `opencode` last in the `balance()` pool, pass `opencode_ok(st)` again, set the opencode cap to 1.

## 2026-12-07: Android pause lifted (Appone)

**Change:** appone AGENTS.md no longer pauses Android (1241adca). PLA-1137 lost its "(paused)" title, so `owner_held` lets it run. PLA-1221 writes `android/PARITY.md`; Android build issues follow at Low priority so iOS work goes first.

**Why:** owner: "we can pickup android tasks now if nothing else in the pipeline". Android gate runs on linuxbox (remote-gate), so expect more gate jobs there.

**Undo:** restore the pause line in AGENTS.md and the "(paused)" titles.

## 2026-11-19: Claude art runs on Opus with `paint`

**Change:** `agent_config` gives Claude art issues Opus, never Haiku. In `heal`, `reroute_claude_art` retags an open Claude art issue on another model (no PR, no running session) to Opus and wakes it with a `paint` instruction.

**Why:** PLA-388 (art on Haiku) ended each session in 25 s with no work, and `retry_limited` woke it every hour. Only Opus drives `paint` on linuxbox well (PLA-378). Owner chose Opus over moving the work to Antigravity.

**Guard:** reroutes and the Antigravity queue skip owner-held issues (title ending "(owner)"). The first version moved held release task PLA-303 to Antigravity because its text matched the art keywords; the supervisor restored it before any run.

**Undo:** remove the `claude and art` line in `agent_config` and the `reroute_claude_art` call in `heal`.

## 2026-11-19: Antigravity art runs on Neon

**Change:** `TIERS["antigravity"]["art"]` is `gemini-4-neon` (medium). New art builds and art fix rounds use it; code, sound and reviews stay on Hydrogen.

**Why:** owner: "try neon instead of hydrogen for some of the antigravity work". Hydrogen's creature poses drifted between poses and styles (Kettle Tortoise, Lamplighter, Diving Bell Crab).

**Art check:** `is_art_issue` also matches pose and paint words (`PAINT_WORDS`). Creature issues mention sound too, so the keyword label said "sound" and creature fix rounds ran on Hydrogen.

**Watch:** first-review pass rate of Antigravity art PRs from here on.

**Undo:** remove the `art` tier.

## 2026-11-19: stop hung Antigravity jobs

**Change:** a running Antigravity job whose log and worktree have not changed for 20 min (`agy_hung`) is stopped with its children; the normal finish path then pushes its commits.

**Why:** the PLA-354 job finished at 00:12 but agy waited on its own `tail -f` background tasks (up to 90 min), blocking the one-job queue. The supervisor killed the tails by hand at 01:01.

**Undo:** remove the `agy_hung` check in `run_antigravity`.

## 2026-11-18: Antigravity starts new work oldest first

**Change:** `run_antigravity` takes new issues through `agy_queue` (lowest issue number first). Fix rounds still go first.

**Why:** issues came newest first, so follow-ups (PLA-373 to 380) kept jumping ahead of the 10 creature issues rerouted from Codex at 19:39 (PLA-354 to 363), which never started.

**Undo:** loop over `issues` instead of `agy_queue(issues)`.

## 2026-11-18: no new PR for a branch whose PR merged

**Change:** `missing_prs` skips branches that already have a merged PR.

**Why:** after #332 merged, a stale Claude fix round pushed the same branch again and heal opened #336 for it (after the supervisor closed #334 for the same reason).

**Undo:** pass `merged=()` in `open_missing_prs`.

## 2026-11-18: late Antigravity fix rounds do not open new PRs

**Change:** `agy_finish_action` drops the result of a fix round (job based on a PR branch) when that PR is no longer open, and comments on the issue instead of opening a PR.

**Why:** a fix round on #332 finished after #332 merged; the factory pushed the deleted branch again and opened #334 with worse art. The supervisor closed it.

**Undo:** make `agy_finish_action` return "create" when there is no open PR.

## 2026-11-18: Antigravity merges main into its conflicting PRs

**Change:** `agy_round_due` gives an Antigravity PR that conflicts with main a fix round ("merge origin/main, keep both sides, run the gate"), once per head.

**Why:** `rebase_needed` only asks running Cyrus sessions to rebase. Antigravity PRs have no Cyrus session, so creature PRs #326, #330 and #332 sat CONFLICTING until the supervisor merged main by hand.

**Undo:** make `agy_round_due` return None for the conflict case.

## 2026-11-18: new creature sounds merge after review

**Change:** `auto_merge_ok` lets a PR merge when its only audio files are newly added `Appone/Audio/signature-*.caf` or `hit-call*-N.caf` (new arrival calls) files and new `scripts/generate_*.py` generators. Changed or deleted sounds, and other new audio, still wait for the owner.

**Why:** owner: "Auto sounds for now" during the 100-creature batch. The owner listens in TestFlight.

**Undo:** make `new_creature_sound` return False.

## 2026-11-18: started Codex work moves off Codex when Codex is out

**Change:** `reroute_codex_out` (in `heal`) retags open `[agent=codex]` issues with no running session while `codex_ok` is false. Art moves to Antigravity (delegate cleared when there is no PR, so `run_antigravity` starts it; kept when there is a PR, so Antigravity only runs its fix rounds). Other work moves to Claude Opus with a wake comment.

**Why:** Codex hit its weekly limit (reset 2026-11-21 12:46). 11 started creature issues kept dying with `error_during_execution`, which has no "usage limit" text, so `retry_limited` never fired and `rescue_stuck` sent them back to Codex.

**Undo:** remove the `reroute_codex_out` call in `heal`.

## 2026-11-18: linuxbox trial on real easy work

**Change:** `local_trial` sends the next `state.json` `local_trial` (set to 10) easy, untagged code or writing issues to OpenCode, where the easy tier runs linuxbox (`qwen3.8-flash-next`, local). Art, sound, hard and tagged issues are not touched. Each dispatch uses one slot; at 0 the normal balancer is back.

**Why:** the new linuxbox coding model passed 3 of 4 hard Swift tasks (LRU cache, seeded shuffle and weighted pick, Swift 6 actor) at 5/5, but took 3–20× longer than the cloud models and failed the geometry task. Owner: "give it that real stuff as more tests".

**Watch:** first-review pass rate and fix rounds for the `dispatched ... (linuxbox/linuxbox-model)` lines in `review.log`, compared with Haiku and Luna on easy work.

**Undo:** set `local_trial` to 0 in `state.json`.

## 2026-11-18: reviews spread across vendors

**Change:** `reviewer_for` picks the least-used reviewer of the day among Antigravity, Codex and Claude that is up and is not the builder's vendor. The builder's own vendor reviews only when no other reviewer is up, so a PR never blocks. Counts live in `state.json` `reviews_today`.

**Why:** Antigravity reviewed every PR while up, including PRs Antigravity built (no cross-vendor check), and it runs one job at a time, so review passes ran 20–35 min and held merges. Owner: "spread the reviews better, cross vendor for sure."

**Note:** the Codex reviewer now runs Terra and the Claude reviewer runs Opus (the `exec` tiers).

**Undo:** make `reviewer_for` return `"antigravity"` when it is up.

## 2026-11-18: Terra and Opus build; Luna and Sonnet step back

**Change:** `TIERS["codex"]["exec"]` is `gpt-6.1-terra` (was `gpt-6-luna`), and `TIERS["claude"]["exec"]` is `opus` (was `sonnet`). Luna and Haiku keep the `easy` tier. Cyrus `codexDefaultModel` is `gpt-6.1-terra`. Commit 0ec91ce.

**Why:** review data from `review.log` (Nov 9–18), counting first reviews by the model that built the PR:

| Builder | Issues | Passed first review | Failed reviews per issue |
|---|---|---|---|
| Codex Terra | 21 | 71% | 0.3 |
| Codex Luna | 27 | 62% | 1.0 |
| Claude Sonnet | 76 | 59% | 0.9 |
| Claude Haiku (easy only) | 6 | 83% | 0.2 |

Every failed review costs a fix round (another builder session plus another review) and wall-clock time. A stronger model that passes the first time can cost less in total than a cheaper model that needs one or two fix rounds. The owner is on the Claude Max plan, so Opus quota is less scarce than before.

Data caveat: the groups got different work (Terra got planning-heavy issues, Luna got most builds), so the comparison is not a controlled test.

**Watch:** first-review pass rate by model (count first review verdicts per `dispatched ... (model)` line in `review.log`; recheck after about 30 more issues), Codex quota exhaustion (all Codex sessions die with `error_during_execution`), and Claude weekly usage.

**Undo:** set the two `exec` values back and update the tier tests in `test_review.py`.

**Not done:** Codex Sol stays banned. Terra fails rarely, so Sol would cost much more quota for little gain.

## 2026-11-18: linuxbox `/v1/decide` routes first

**Change:** `classify_issue` asks linuxbox's `/v1/decide` (schema-enforced enum answers with confidence, about 1 s, local) first. It uses the answer when the kind confidence is at least `DECIDE_SURE` (0.8); otherwise Haiku decides. Commit 7ac17a6.

**Why:** on 28 issues Haiku had routed, decide agreed on kind 19 of 20 times at confidence ≥ 0.8 and 4 of 8 below it. Thinking mode (`think: true`) took 10–38 s and was no better, so it is not used.

**Undo:** make `decide_label` return `None`.

## 2026-11-18: faster review retries

**Change:** a review with no readable verdict retries after 5 min (was 30). Antigravity reviews stop after 15 min (was 90). Commit 35cf4e2.

**Why:** PR #291's review ran 35 min, printed no verdict, then waited 30 more min. Reviews normally take 1–5 min.

## 2026-11-19: Antigravity push merges a newer branch head first

PLA-357: an Antigravity fix round started from an old branch head. Its push was rejected (non-fast-forward), the result was ignored, the worktree was removed, and a 77-minute repaint was lost; heal then re-readied the old head. `push_branch` now fetches and merges the newer head and pushes again. On a conflict it keeps the worktree, comments to the owner, and does not mark the PR ready.

## 2026-11-19: An Antigravity job's quota error pauses Antigravity

A Tinderfox fix round ended with "Individual quota reached ... Resets in 126h58m". Only the 30-minute probe could notice, so new jobs and reviews kept going to Antigravity. `note_agy_quota` now reads the job log when the job ends and sets `agy_down_until`.

## 2026-11-19: A sound-script edit alone does not hold a PR

#363 and #364 passed review but were held for the owner because they added their creature to `scripts/generate_creature_signatures.py`. A script edit changes no sound the owner hears; changed `.caf` files do. `auto_merge_ok` now holds only for changed (not new) audio files.

## 2026-11-19: Claude usage limits are retried, fix rounds too

Claude sessions stopped with "You've hit your 5-hour limit · resets 11:30am" and nothing restarted them. `limit_reset` knew only the Codex wording, and `retry_limited` skipped issues with an open PR, so fix rounds that stopped at a limit stayed dead. Both now resume once the limit resets.

## 2026-11-19: Sonnet builds; Opus plans, arbitrates, paints and fixes red main

Owner: the Claude 5-hour limit ran out with Codex and Antigravity both down and Opus doing all building, fix rounds and reviews (61 Opus vs 5 Haiku sessions in a morning). Now Sonnet (`exec`) builds, runs fix rounds and reviews. Opus (`plan`) plans, runs the arbiter and red-main repair. Opus (`art`) drives `paint`. Haiku (`easy`) takes easy work. Fable is never used unless the owner asks.

## 2026-11-19: The main gate gets the simulator lock first

The main gate on 8b01601d waited its whole 40 minutes for the simulator lock while builder gates kept taking it, then gave up, so main went unchecked. The main gate now runs with `SIM_LOCK_PRIORITY=1`; appone `scripts/sim-lock.sh` (PR #386) makes new runs hold back while it waits. Without #386 on main the variable does nothing.

## 2026-11-19: "No sound" is not a sound request

`sound_guard` failed PR #390 because its spec said "No sound." and also used "add". Phrases like "no sound", "without audio" are now removed before the check.

## 2026-11-20: Fable art issues keep Fable

The art heal moved PLA-441 from the owner-chosen Fable to Opus. It now leaves `model=fable` alone, like `model=opus`. Fable runs only when the owner tags it.

## 2026-11-20: "Owner approves ... before merge" holds the PR

PR #411 auto-merged although its spec said "The owner approves the look before merge." `OWNER_MERGES` now also matches "owner approves/approval ... before merg".

## 2026-11-20: Owner mail no longer promises a phone install

The mail said "The factory then installs main on your phone." No code does that. Removed the line.

## 2026-11-20: Retry Linear 5xx once

A single Linear 503 crashed a whole factory pass. `linear()` now waits 5 s and retries once on any 5xx.

## 2026-11-28: free scanners before the LLM review
Owner OK. `scanners.py` runs gitleaks (on the PR commits), semgrep (p/default), swiftlint, detekt, ruff, shellcheck and
osv-scanner (only when a dependency file changes) on the PR's changed files. gitleaks findings fail the pre-check (no
LLM review). Other findings on changed lines go to the reviewer prompt as hints. Tools are from arm64 Homebrew
(/opt/homebrew/bin); a missing tool is skipped. Tighten to blocking per tool after the configs are tuned.

## 2026-11-28: PRs run targeted tests, not the full gate
Owner: "full simulator only before App Store and TestFlight, otherwise use smaller test harness for targeted testing".
Builders and fix rounds run only the tests for the issue (`scripts/sim-test.sh -only-testing:...`). `scripts/gate.sh`
runs on main after merge (the main gate stays the safety net) and before TestFlight or App Store. pr_lint accepts any
test command with the head SHA.

## 2026-11-28: slot caps per vendor, not per project

Owner: Claude 4, Codex 1, Antigravity 1, OpenCode 1 open delegated issues, across all projects. Each factory saves its
counts in its state file (`vendor_counts`) and adds the other projects' counts before it dispatches. The per-project
`FACTORY_MAX_ACTIVE` cap is removed from the Appone and Apptwo launch agents. Sessions that ended with no PR count
toward neither cap (`idle_keys`).

## 2026-12-06: nothing sits stuck; the owner's phone gets the alerts (linuxbox)
Owner: "nothing should be stuck ever; the supervisor should make things run and find these issues; or somehow I need
to know when I'm the holdup." And: Claude merges its own forgewright PRs once the tests pass.
- `start_github_work`: on GitHub the `fx:ready` label beats the lane's done list (#15).
- `supervise_gh.py` + `forgewright-supervise@.timer` (15 min): stuck ready/plan/building/review cards, dead lane
  processes and a dead loop wake a headless Claude; ready gates and needs-owner cards left for the owner go to the
  phone as one list (#15, #19).
- `phone_push.py`: ntfy topic `FACTORY_NTFY_TOPIC` in `factory.local.env`; `desktop_notify` calls it, so every owner
  alert on Linux reaches the phone. **Mac: not wired yet.** `mail()` on the Mac does not call it.
- Sound guard: path segments (`scripts/core/audio.gd`) are not sound requests; cards that wire already-imported
  sounds pass; `.ogg` counts (#14).

## 2026-12-07: lessons loop and scanners on Linux (linuxbox)
Owner: "are we learning from failures?" and "did we implement deterministic ... scanners like macbook uses?"
- `lessons_file` project key: the file's text goes into the local plan prompt and the plan review; a daily retro in
  `supervise_gh.py` updates it (#21). **Mac: off** until a project sets the key and `supervise.py` gets a retro.
- `scanners.py` finds tools in Homebrew, `~/.local/bin` and the system paths; `gdlint` added for GDScript; `scan()`
  returns `missing` and the reviewer is told which scanners did not run (#22). Linuxbox has ruff, semgrep, gdtoolkit,
  shellcheck-py (`uv tool install`), gitleaks 8.30.1 and osv-scanner 2.7.1 (release binaries in `~/.local/bin`).
- `AGENTS.md` added to this repo: the rules above for any agent that works on the factory.

### For the Mac to adopt (nothing here changes the Mac until it is done)
1. `git -C ~/.cyrus/factory pull`, then run the tests on the Mac (the `test_xcodebuild_lock` tests only run there).
2. Phone push: put the same `FACTORY_NTFY_TOPIC` in the Mac's `factory.local.env` and call `phone_push.push` from the
   Mac's owner mail path, if the owner wants Appone alerts on the phone too.
3. Lessons: add a lessons file and a "read it" line to each product repo's AGENTS.md (the owner's call for
   appone), set `lessons_file` in a `projects/<project>.toml`, and port the daily retro to `supervise.py`.
4. Check `scanners.missing_tools` on the Mac: a tool that Homebrew lost is now reported, not skipped.
- Arbiter merge of a conflicting PR: `conflict_first` turns it into a fix round that only merges main, and the next
  look merges it. Before, the merge failed and the card went to the owner (Demo Game PR #282, Dec 7).
- New test, unrun class: `pr_lint` reads each changed Swift test file, finds the class of every new `func test...`
  and fails the pre-check when the PR body names no run of that class. Appfour PR #89 put its test in
  `PairLeadTests` (file `ComboEffectsTests.swift`), ran only `ComboEffectsTests`, and main went red (PLA-1226, Dec 7).
- Supervisor: a dead builder pid wakes Claude only when its log is older than `DEAD_GRACE` (15 min). A builder that
  ends between two passes is collected by the next pass; the check woke Claude for nothing (Demo Game DR-296, Dec 7).
- Supervisor (Mac `supervise.py`): a builder past `LONG_RUN` wakes Claude only when it also had no Cyrus event and
  no worktree change for `QUIET` (20 min). Three wakes on Dec 7 (PLA-1227, PLA-1224, PLA-1231) found live builders
  that ran slow linuxbox Android gates. Watch: a builder that loops and keeps writing files is not reported.
  Undo: set `QUIET = 0`.
- Supervisor (Mac `supervise.py`): a session in the Cyrus queue (a `Starting agent session` line with no
  `session_started` event and no end, younger than `QUEUE_MAX`, 3 h) counts as a live builder. On Dec 8 two fix
  rounds (appone #879, appthree #112) waited behind 5 running sessions and the check woke Claude for "no live
  builder". Watch: OpenCode logs no `session_started`, so a dead OpenCode builder is hidden for up to 3 h.
  Undo: make `queued_sessions` return `{}`.
- Supervisor (Mac `supervise.py`): a queued session with no process in its worktree is never "may be hung". On
  Dec 8 the appone #879 fix round waited 67 min behind four live sessions and the check woke Claude. A queued
  key with a process (OpenCode) is still checked. Undo: make `queued_only` return `set()`.
- PR comment relay: a comment on a PR that is no longer open is marked seen and not sent (`pr_open` check), and
  builder evidence with the SHA in backticks ("head `32c52e0`") counts as builder evidence. appthree #97 (PLA-1239,
  Dec 8) merged 8 s before the relay step; the relay woke the builder, Cyrus moved the Done issue back to In Progress,
  and it was woken again with nothing to do. Watch: an owner comment made in the pass that merges a PR is dropped.
  Undo: remove the `pr_open` check in `relay_pr_comments`.
- BLOCKED build: when the PR body carries the builder's `BLOCKED: <reason>` (GitHub backend only), a failed review
  goes straight to the arbiter with that reason, with no fix round (`blocked_reason`). demogame PRs #308, #328 and
  #333 (Dec 7-8) each ended in BLOCKED and still got two fix rounds that could not pass; DR-288 took 3 PRs and 6 FAILs.
  Watch: a stale BLOCKED line left in a body after the block is gone. Undo: drop `and not blocked` in `review()`.
- Antigravity out of quota (GitHub lane): while `agy_down_until` is more than `AGY_OUT_WAIT` (30 min) away,
  `agy_out_to_claude` moves fx:ready `owner:agy` cards to `owner:claude`. demogame #335 (Dec 8): the ladder sent a
  twice-failed local card to Antigravity 4 days before its quota reset, and it sat ready. Watch: Claude takes all
  middle work during a long outage. Undo: drop the call in `run_side`.

## 2026-12-08: easy Claude work goes to linuxbox first

Owner: "Yes do that" (route all small, easy issues to linuxbox first, Claude as the fallback after a stall). `local_trial` now also takes untagged or `[model=haiku]` easy code/writing that would go to Claude, not only Codex work. `[agent=...]` and other `[model=...]` tags still win. The existing heal (restart a stalled OpenCode issue on Sonnet) is the fallback. Before: linuxbox got 5 jobs in two days, Claude 49.

## 2026-12-08: two Qwen rules in the local-model brief

From Linuxbox Control (public Qwen4 write-up, also in linuxbox's opencode AGENTS.md): wait for long commands instead of polling, and count with `wc -l`/`rg -c`/`jq`, not by reading. The "read only the needed part" rule was already there. Thinking stays ON for builder jobs on linuxbox-model (16-task test: 15-16/16 on vs 10-13/16 off); only labeling runs with thinking off.

## 2026-12-08: a Claude job's session transcript counts as activity

The hung check (20 minutes with no change in the job log or worktree) stopped a live Claude fix round on
demogame #335: `claude -p` prints only at the end and the job was trying image seeds in /tmp. `agy_last_change`
now also reads the mtime of the tree's transcripts under `~/.claude/projects/`.

## 2026-12-08: main gate stops its leftover tests

Main gates on Appone d6cbe399 and 80c974dc gave up after 60 minutes. Each left its `xcodebuild test` running
with no parent and no simulator lock, so the next gate and builder tests ran on the same simulator and hung
(the watchdog killed several). The main gate now records the pid of its session and, when the gate ends or
gives up, stops that process group with `os.killpg` (first try was `pkill -TERM -s`: macOS pkill has no `-s`,
it printed "illegal option" and stopped nothing; the test mocked the call, so a real-process test now covers it).

## 2026-12-08: a worktree from another repo is removed

The owner moved PLA-1268 from Appone to Appfour. Cyrus found `~/.cyrus/worktrees/PLA-1268` (a Appone
worktree) and used it again, so the builder ended twice with no PR. `drop_foreign_worktrees` (Cyrus heal) now
compares each open delegated issue's worktree with this project's clone. A worktree of another clone with no
unsaved work and no live session is removed with its branch, and the issue gets a start comment. Watch for
`heal: ... worktree was from another repo`. Undo: remove the call in `heal_cyrus`.

## 2026-12-08: A ready card behind work in its own lane is queued, not stuck

`supervise_gh.find_problems` called demogame #346/#347 stuck (ready 578 min, lane `oc` "idle"). The lane was
working on #344/#345: its job slot is empty between jobs (plan stage, fix plan). Now a lane with a card in
`fx:plan` or `fx:building` touched in the last `READY_STUCK` counts as working. Undo: drop `working`.

## 2026-12-08: The main gate waits for a calm host

The gate on appone 98e40fa1 started at 5-minute load 166 (four builders plus Android builds). Four timing
tests read 0, main went "red" and an Opus fix session started (PLA-1278). All four passed on the same commit at
load 8. `main_gate` now starts a local gate only when the 5-minute load is at or below `GATE_MAX_LOAD` (40, the
line where `adjust_slots` takes a slot away). Watch for `main gate on ... waits`. Undo: remove the load check.

## 2026-12-08: A side lane's fix round with no commit goes to Claude, not the owner

demogame #345: the local model server died (`ErrorDeviceLost`) in the second fix round of PR #369, so the round
made no commit and the card went to `fx:needs-owner`. Nothing in it was the owner's to decide. On GitHub,
`fix_round_to_claude` now moves the issue to `owner:claude` and back to `fx:review`; the Claude lane picks up the
failed draft PR. A Claude fix round with no commit still asks the owner. Undo: remove the `elif` in `run_side`.

## 2026-12-08: A site-only PR can use the site test as its test result

Apptwo PR #71 changed only `site/` and `scripts/test_site.py`, but the pre-check failed it for "No test result" and
asked for a simulator test. `pr_lint.py` now accepts `python3 scripts/test_site.py` as the test result when every
changed file is under `site/` or is `scripts/test_site.py`. The head SHA is still required. Built by the linuxbox
model in a scratch copy (Apptwo issue), applied here by the supervisor. Undo: remove `site_only` from `lint` and
`body_findings`.

## 2026-12-08: A main gate killed by a signal runs again; it is not red
A Appfour builder ran `pkill -f swift-test; pkill -f xctest` for its own test and killed the main gate's
`swift test` on 9cca141 (exit 143). The factory filed a "main is red" card and queued an Opus fix for good code.
Exit 137 or 143 now means `killed`: no card, the gate runs again on the same commit.

## Builders run long jobs in the foreground (2026-12-09, DR-420)
A `claude -p` builder backgrounded a paint run and ended its turn to wait for it; the job died with no commit twice.
The Claude lane bans Monitor/ScheduleWakeup and the GitHub builder rule says: foreground with a timeout, or poll in a loop.

## 2026-12-09: Claude spend per issue in the daily report

Owner wants consumption cost and accuracy measured. `cost.py` reads Cyrus session logs
(`~/.cyrus/logs/<issue>/session-*.jsonl`); result lines are cumulative per session, so each session counts its
largest `total_cost_usd`. The daily report adds the 24-hour total and the five most expensive issues.
`python3 cost.py 7` prints a week. Prices are API prices (on the subscription they show where usage goes). Codex,
OpenCode and the factory's own review and arbiter calls are not counted yet. Undo: drop `spend` from `gather`.

## 2026-12-09 — Arbiter fix round with a live session waits four hours

PR #885: the arbiter's fix round queued 40 minutes in Cyrus, then ran the Android gate. At two hours it had local
commits and a gate still running, but the owner was asked. `arbiter_fix_pending` now gives a live session
(`session_running`) twice `ARBITER_FIX_WAIT`. Undo: drop the `running` argument.

## 2026-12-09: Local-model brief: poll a backgrounded command
OpenCode moves a shell command past its 600 s timeout to the background. Qwen then waited for a notification that
`opencode run` never sends, and sat idle until heal killed it after 60 min (two Appfour lint cards). The brief now
says: no notification comes; poll the output file with `sleep 120; tail -5`.

## 2026-12-09: Pre-check wants -warnings-as-errors when the gate uses it
appthree PR #131 ran `swift test` without `-Xswiftc -warnings-as-errors`, passed review, and turned main red on a
stray `try` (PLA-1314). When a repo's `scripts/gate.sh` runs `swift test` with that flag, pr_lint now fails a PR
body whose `swift test` lines lack it. Repos whose gate does not use the flag are unchanged.

- 2026-12-09 (PLA-1250): a Claude usage-limit retry moves to Codex only when the Codex probe is ok; otherwise it stays on Claude. A spent Codex killed the round in 5 s and PR #885 sat 2 hours.

## 2026-12-09: Opus reviews Claude's own builds; Linuxbox reviews a few a day; Antigravity re-probed hourly
Owner asked. Codex, Antigravity and Kimi were all out, so Sonnet reviewed Sonnet's builds all day (36 reviews).
- When Claude must review a Claude build, the review runs on Opus. Cross-vendor Claude reviews stay on Sonnet.
- Linuxbox (OpenCode `linuxbox/linuxbox-model`) joins the reviewers on Linear lanes, at most 3 reviews a day per
  project, never for PRs the local model built. GitHub-backend hosts are unchanged.
- A stored Antigravity outage no longer blocks for its full reset time: agy_ok probes again each hour. A 75 h reset
  kept Antigravity out while Hydrogen answered ok again.
- The Cloudflare tunnel runs with `protocol: http2` in `~/.cloudflared/config.yml` (2026-12-09). After a network
  outage, QUIC streams kept timing out: Linear AgentSessionEvent webhooks died mid-request, Linear marked the sessions
  stale, and no builder started (PLA-1259, PLA-1280, PLA-1286). cloudflared's own precheck suggests http2.
- An arbiter follow-up ("Finish the arbiter's fix") says first that its PR is merged and work starts from origin/main
  in a new PR (2026-12-09). The fix text was written for the open PR ("at head X", "rewrite the PR body"), so the
  builder of the follow-up chased a merged PR, opened no PR and ended twice.
- The docs (README, how-it-works, setup) use simplified technical English (ASD-STE100 style): short sentences, one
  instruction for each sentence, the same word for the same thing (2026-12-10). The reader is a colleague who
  rebuilds the factory. The banner and diagrams use steel blue and gray, not orange, and the hammer has a real
  hammer head.
- The public copy (Forgewright) uses the name `forgewright` in all places: paths, units, env vars and lane
  markers (2026-12-10). `make_public.py` makes the change. A new install has no old state, so nothing breaks
  there. The private repo keeps `forgewright`, because the live Mac and Linux hosts use those paths and markers.
- `ghdash.py` is the dashboard for GitHub-backend projects (2026-12-10). Before it, the only page was part of the
  owner's own LLM dashboard, which is not in this repo, so a new install had JSON only. It is stdlib only and
  listens on 127.0.0.1. Its buttons change GitHub, so it checks the Host header and a token from its own page.
- The tests are in `tests/`, not in the repo root (2026-12-10). The root held 44 `.py` files, 23 of them tests.
  `tests/conftest.py` puts the root on `sys.path`, so a test still does `import review`. The factory scripts
  stay in the root: the timers start them by path.
- `phone.py` is now `iphone_install.py` (2026-12-10). Its name looked like `phone_push.py`, but it builds the iOS
  app and installs it on the owner's iPhone. Its state files keep their names (`phone.json`, `phone.log`,
  `phone-build/`), so the install history stays. The Mac launchd job must start the new file name.
- The Mac-only scripts are in `mac/` (2026-12-10): `supervise.py`, `status.py`, `asc.py`, `iphone_install.py`,
  `cost.py` and the `xcodebuild` wrapper (was `bin/`). Each puts the repo root on `sys.path` to import the shared
  scripts. `report.py` stays in the root, because `review.py` imports it. The Mac launchd jobs and the
  `~/.local/bin/xcodebuild` link must use the new paths.
- The GitHub-only scripts are in `github/` (2026-12-10): `supervise_gh.py`, `ghstatus.py` and `ghdash.py`.
  `gh_issues.py` stays in the root, because `review.py` and `seed.py` import it on both hosts. The systemd units
  start the new paths: run `systemd/install.sh <project>` again after the pull.
- The finished plans are in `docs/archive/` (2026-12-10): `backends-plan.md` (complete) and
  `introspection-plan.md` (partly complete). `docs/` now holds only the current docs. A test checks that each
  path to this repo's own docs still exists.

- 2026-12-11: a "<reviewer> reviewing" status older than 2 hours is a dead review; heal starts it once more per head.
  A 1.5-day network outage killed the re-review of appthree PR #138 mid-run; its status stayed pending and nothing retried.

- 2026-12-11: after the `mac/` move (#73), the Mac launchd jobs `com.appone.factory.status` and `.supervise` still started the old root paths and failed (supervise exit 2 since 2026-12-10), and `~/.local/bin/xcodebuild` pointed at the deleted `bin/xcodebuild`, so test runs skipped the machine-wide lock (load average 190). Fixed by hand: both plists now start `mac/status.py` and `mac/supervise.py`, and the link points at `mac/xcodebuild`.

## 2026-12-11: supervise.py reads the factory root

After the mac/ move, supervise.py looked for review.log and state*.json in mac/. It found none, so loop age was inf and it crashed (NaN) each run. HERE is now the factory root. Test: test_layout.test_supervise_reads_factory_root_not_mac.

## 2026-12-12: strict swift pre-check only when Swift changed

appthree #141 changed only WAVs and a Python script, but the pre-check failed it for a `swift test` run without `-warnings-as-errors`. That made a third failed review and sent the PR to the arbiter. A Swift warning cannot come from a PR with no `.swift` file, so pr_lint now asks for the flag only when the diff has a `.swift` file. Test: test_pr_lint.StrictSwiftTest.test_no_swift_change_not_flagged.
- The learning loop closes (2026-12-12). The retro already wrote lessons for 4 roles, but only the planner read
  them. Now the builder gets "For builders" and the reviewer gets "For reviewers". Each review verdict is kept
  for 4 weeks; the weekly fail rate goes to the retro prompt and the dashboard, so we can see if lessons work.
- Lessons get an A/B score (2026-12-12). A fail rate alone cannot say which lessons change helped. Each verdict
  now keeps the lessons file's git hash; ghstatus scores each version (first-try pass %, review rounds) and
  compares the newest with the one before after 5 finished issues each. "Worse" tells the retro to revert.
  Real reviews are the benchmark: no extra model runs, no cost.
- Fixed and broken kinds per lessons version (2026-12-12). From AutoSaddler's reflection step: one score per
  version hides a lesson that fixed one kind of failure and broke another. Kinds come from fixed keywords,
  not a model, so they are free and stable. We did not take AutoSaddler itself: it replays benchmarks offline.
- The lessons score weighs cost (2026-12-12). From HarnessMM: success alone rewards a lesson that passes more
  by making every run longer. Each run keeps agent seconds (always known) and tokens (only when the tool
  prints them, so a token average uses only issues whose every run reported tokens). Agent minutes decide
  "costly"; tokens are shown for context. No change to how builders run.

## 2026-12-12: install names are settings, not code

Forgewright is now the code the owner's factory runs (no private fork). The public copy had project, app, bot and
host names written into the code, so a real install could not run it unchanged. Each name is now a setting in
factory.local.env or env (FACTORY_NAME, FACTORY_BOT_LOGIN, FACTORY_PRIMARY, FACTORY_APP, FACTORY_LOCAL_BOX,
FACTORY_TMP_PREFIXES, FACTORY_LINEAR_OWNER_KEYCHAIN, FACTORY_SUPERVISE_REPOS). The defaults are the old placeholders,
so tests and a fresh install see no change. Per-project test hints moved to FACTORY_TARGETED_TESTS / targeted_tests.
Test: tests/test_install_names.py.

## 2026-12-12: the Mac (Linear) lanes learn too

Owner: turn on self-improving for the Mac factory. The Linear review prompt now gets the "For reviewers" lessons,
and mac/supervise.py runs a daily retro per lane (one lane a pass, only when no problem is waiting). The lessons
file comes from FACTORY_LESSONS_FILE (each lane's plist and the supervise plist); empty turns it off. Verdicts
already keep the lessons version, so the A/B score works for Linear lanes. Builders are Cyrus sessions, so each
product repo's AGENTS.md tells them to read the lessons file. Tests: tests/test_mac_learning.py.

## 2026-12-12: the harness, not AGENTS.md, carries factory rules to builders

Owner: "Why is this AGENTS.md driven and not by virtue of running in the Forgewright harness?" Two changes:
- .factory/ISSUE.md (written for each Cyrus worktree) now ends with the "For builders" lessons. Product repos
  need no "read docs/lessons.md" line, and any install gets it for free.
- Each main gate result goes on the commit as a GitHub status (context factory/main-gate, with the test totals).
  Agents no longer get "run the gate on main and record it" tasks; the factory's own gate is the record.
Tests: tests/test_mac_learning.py (BuilderLessonsInIssueFile, MainGateStatus).

## 2026-12-12: Shared modules stay importable on Python 3.9
The Mac supervisor runs /usr/bin/python3 (3.9). Its daily retro imports github/ghstatus.py, whose top-level
`import tomllib` (3.11+) crashed every retro tick. Any module the Mac jobs import makes tomllib optional, as
projectcfg.py does. Test: tests/test_supervise.py (RetroImportTests).

## 2026-12-12: Paused hours are not stuck hours
The night stop (and a host switch) pauses both the factory and its supervisor. On resume, every card in a stage was
"untouched 15 h" and woke Claude before the factory's first pass could move them. The GitHub supervisor marks the
first tick after a gap of an hour or more as the resume time and counts stuck ages from it.
Test: tests/test_supervise_gh.py (test_paused_factory_hours_do_not_count_as_stuck).

## 2026-12-12: agents never touch a physical device

A builder checking audio ran `xcrun devicectl ... process launch` on the owner's unlocked phone. Guards:
- mac/xcrun (new wrapper) refuses `xcrun devicectl device ...`; mac/xcodebuild refuses a physical destination
  (8-16 hex UDID, or `platform=iOS,`). Simulators and `generic/platform=iOS` archives pass. FACTORY_PHONE_OK=1
  is for the owner's own tools only. Install both as symlinks in ~/.local/bin, ahead of /usr/bin.
- .factory/ISSUE.md tells every builder the rule.
- mac/iphone_install.py (hourly Debug installs on the owner's phone) is removed: phones take store or beta builds only.
An issue that needs a real-device check goes to the owner, never to an agent.
Tests: tests/test_physical_device_guard.py.

## 2026-12-12: "Human play-test" issues are owner-held
A follow-up titled "Human play-test: ..." went to a builder twice (dispatch, then idle wake). Only a person on a
real phone can play it, so each builder stopped with no PR and the supervisor saw a stuck builder. `owner_held`
now matches "human play-test"/"playtest" titles: never dispatched, never woken. Test: test_human_play_test_is_owner_held.

## 2026-12-13: No wake while a builder question is open
A builder asked the owner which rule to relax. The rescue wake ("unsaved work") and the idle wake sent it back
to work with no answer, so each session asked again and ended with no PR. `awaits_answer` now skips both wakes
while the newest comment is the factory agent's question. Test: OpenQuestionWakeTests.

## 2026-12-13: A second rescue goes to Claude
A Codex session left unsaved work, was rescued, and stopped again with the work still uncommitted and no PR.
The rescue sent it back to Codex each time. Now the second rescue of an issue goes to Claude.
Test: RescueAgentTests.test_second_rescue_goes_to_claude.

## 2026-12-15 — Usage report says "subscription, no charge"

The owner read "Claude agent spend (API price)" in the daily report as API billing. The factory runs Claude on the
claude.ai subscription; no API key is set. The line now reads "Claude usage, last 24 hours: N sessions, worth $X at
API prices (subscription, no charge)". Undo: revert the label in `mac/cost.py`.

## 2026-12-15 — Daily report goes to ntfy when Linux has no mail

The Linux host cannot send mail, so `report.py` stopped at "REPORT_EMAIL is not set" and the owner got no report.
`report.deliver` now pushes the report to the ntfy topic (FACTORY_NTFY_TOPIC, up to 4 KB, default priority) when
the host is not a Mac and mail is not set up. The Mac still mails it. Undo: call `send(recipient(), ...)` again.

## 2026-12-15 — A running PR review counts as touched

A slow local-model re-review ran with no log line until it ended, so the supervise check called the PR "ready but
untouched" and woke a supervisor for nothing. `supervise.review_issues` reads live process cwds in
`review-worktrees/PLA-N-*`; the ready-PR check skips those keys. Undo: drop the `reviewing` argument.

## 2026-12-15: A broken host toolchain is not a red main

Xcode updated itself overnight and its first-launch step did not run. The main gate log said "CoreSimulator is
out of date", so main went "red" and an Opus fix session started on code that was fine. `main_gate` now checks
the log for `HOST_FAULTS`: on a match it alarms the owner once per commit, files no issue, sets no commit status
and runs the gate again after `RED_RERUN_AFTER`. Undo: remove the `host_fault` branch in `main_gate`.

## 2026-12-15 — FACTORY_NO_SIM: code now, test later

An Xcode update broke the simulator, and the owner could not fix the host. The owner said: skip simulator testing,
code everything, test later. `FACTORY_NO_SIM=1` in factory.local.env puts one note in front of the lessons that every
planner, builder (ISSUE.md too) and reviewer reads: run no simulator, UI or screenshot tests, run only tests that need
no simulator, and do not fail a PR for missing simulator evidence. The main gate still runs each hour and still guards
TestFlight. Undo: remove the line from factory.local.env.

## 2026-12-15: Linear workspace slug is a setting
Issue links used a hardcoded workspace slug. It is now `FACTORY_LINEAR_WORKSPACE` in factory.local.env (default `example`). A test fails if a private slug comes back into the code.

## 2026-12-15: Lessons over the cap drop whole lines and log it
Two lanes' planner lessons were over the 2,000-char cap and were cut mid-line with no sign. Now the cut drops whole lines and the review log says "over the cap". The retro prompt names the real cap (planner + builder sections under 2,000), not 2,500 for the whole file.

## 2026-12-15: Layered agent context
Owner chose layers over a database. Layer 1: root rules + role lessons (capped). Layer 2: AGENTS.md per folder, with a CLAUDE.md that imports it; agents read it when they touch the folder, and reviewers are told to read it for each changed folder. Layer 3: skills for long how-tos. The retro files a one-folder lesson in that folder's AGENTS.md, and turns a lesson into a check when it can.

## 2026-12-15: A hung side-lane job is stopped with its whole process group
The heal killed only the top process of a hung Antigravity job; a child (`head -n 10`) lived on for 4 hours and kept the issue "live", so its next PR waited 50 minutes for review. `stop_job` now kills the job's process group, then any process whose cwd is still in the job's worktree.

## 2026-12-15: Builders run the free scanners in pr_lint
pr_lint.py now runs the same scanners as the review (gitleaks, semgrep, swiftlint, ruff, shellcheck, detekt, gdlint) on the changed files. A secret fails the lint; other findings on changed lines print as notes for the builder to fix or explain. Builders already run pr_lint before they push, so mechanical findings get fixed before review, with no extra agent.

## 2026-12-15: Small PRs get a fast-track review
A red-main fix PR, or a PR whose issue has the `fast-track` label, is small when it changes 40 lines or fewer (generated and lock files not counted) and touches no image, purchase code, AGENTS.md/CLAUDE.md or workflow. A small PR gets one review by the first reviewer that is up (not the builder's vendor) and merges on a pass, with no `needs-owner`. An issue that says "do not merge" still goes to the owner. An issue that says the owner sent the song or sound skips the audio `needs-owner` step after a normal pass; factory-made sounds still wait for the owner.

## 2026-12-15: A missing Metal Toolchain is a host fault
After an Xcode update the Metal Toolchain can be gone, and the gate fails with "cannot execute tool 'metal' due to missing Metal Toolchain". That is the host, not the code: `HOST_FAULTS` now holds it, so the gate files no red-main issue, mails the owner once and runs again in an hour. Fix the host with `xcodebuild -downloadComponent MetalToolchain` (no sudo). After an Xcode update, check both `xcodebuild -checkFirstLaunchStatus` and the Metal Toolchain (PR #24).

## 2026-12-15: load_state fills in "since" and "done"
A test fixture once replaced the live state file with a dict that had no "done" or "since". Every linear step then failed with KeyError 'done', and the factory dispatched no work for about an hour. `load_state` now sets both keys if they are missing. PR #23 stops tests from writing the live state file; this change makes a damaged state file degrade instead of stopping the lane.

## 2026-12-16: The status page and daily mail are Forgewright's, for every project
Owner: the factory page is Forgewright's, not only Riveting's. `FACTORY_TITLE` (default "Forgewright") names the status page and the daily mail subject. `FACTORY_NAME` stays the factory's Linear user name, and `FACTORY_PRIMARY` stays the shared-jobs project. The page lists open PRs of every repo in `FACTORY_REPORT_REPOS`, each named by its repo, and the factory log merges every lane's review log. When you add a lane, add its repo to `FACTORY_REPORT_REPOS` (the mail said "0 merged" while Jukedrops merged 7 PRs).

## 2026-12-16: Real-device checks wait for the owner
A title that asks for a check "on a real device", "on device", or starts "Device check:" is owner-held, like "Human play-test". Agents have no phone: PLA-1459 and PLA-1466 were dispatched and ended with no PR.

## 2026-12-16: A woken supervisor can run in the factory folder
`FACTORY_SUPERVISOR_DIR` sets the folder where `supervise.py` starts a fresh supervisor. Without it, the folder is the app repo, as before. The Mac sets it to `~/dev/Forgewright` (owner: the supervisor belongs to the factory, not to one app).

## 2026-12-16: The status page reads model health from every lane
Each lane probes OpenCode models in its own `state*.json`. The page read only Riveting's `state.json`, which had no probes, so OpenCode showed "out" while the brainiac model was up. Now, for each model, the lane with the newest probe decides.

## 2026-12-16: A free OpenCode model stands in for Kimi
Owner asked to use the free OpenCode models while Kimi is out of OpenCode Go quota (until early January). `TIERS["opencode"]["free"]` is `opencode/deepseek-v4.1-flash-free`. OpenCode work goes to Kimi, then the free model, then the local model (easy work only), then Claude. Art and hard work still never go to OpenCode. The free tier limit is account-wide: when it hits, the probe marks the model down and work moves on.

## 2026-12-16: Owner approval merges a PR that waits for the owner
On Linear, an owner approval of a PR with `needs-owner` and a failed review now merges it, like on GitHub. Before, the factory waited for a review pass that never came (boxcart #234 sat two hours). A failed review in an open fix round still waits for the next review.

## 2026-12-16: free OpenCode model is Muse Ember 1.1

The owner asked to try Muse Ember 1.1 or HY4 on OpenCode. OpenCode Go is out of monthly quota, so the Go versions of both fail. `TIERS["opencode"]["free"]` is now `opencode/muse-ember-1.1-free`, in place of DeepSeek flash. `opencode/hy4-flash-free` also answers and is the next pick if Muse Ember does poorly. When Go quota returns (early January), try `opencode-go/muse-ember-1.1` and `opencode-go/hy4` against Kimi.

## 2026-12-16: audio the owner already approved merges after a pass
An issue that says "the owner already approved" its audio now merges after a passed review, like "owner-supplied" audio. Before, a song the owner had approved still waited for the owner (PR #246 sat 40 min).

## 2026-12-16: an upload with code names is builder evidence
The PR relay skips an unmarked comment that has an upload and three or more inline code spans, as it skips one with a head SHA. A builder fix-round report with two audio clips and no SHA was relayed as an owner comment and woke the builder for an extra round. The owner writes plain words; a builder report names code.

## 2026-12-18: the factory runs the targeted tests before every LLM review
Rework grew from 1.0 to 1.8 failed reviews per passed review (weeks 47 to 51). In two weeks, 179 of the failures were pre-check PR-body paperwork, such as no head SHA, no test result or "pending", and each one cost a builder fix round. The factory self-check that answers paperwork ran almost never: it skipped app tests that need the simulator, and test files that changed with no new test. Now the factory runs app tests with the lane's `app_test_script` (default `scripts/sim-test.sh`; Raindoku sets `scripts/gate.sh`) and takes the target from an XcodeGen `project.yml`. It runs every class in a changed test file, and it runs the tests on a clean pre-check too. No LLM review starts until the static checks and the unit tests pass. A failing test goes back to the builder with its output.

## 2026-12-18: the PR body answers each acceptance item with evidence
In two weeks the LLM reviews gave 96 "spec not met" findings and 52 "no evidence" findings (683 in all). Now an issue whose description has `## Wanted` or `## Acceptance` lists needs a PR body with `## Acceptance checklist`: one checked `- [x] <item> — evidence: <test, file, or link>` line for each item. pr_lint (the builder, from `.factory/ISSUE.md`) and the pre-check (the factory, from the issue) fail a missing checklist, too few items, an unchecked item, or empty evidence. The LLM review then reads a map of claims to check, not a free-form report. The check counts items; it does not judge if the evidence is true. That stays with the review.

## 2026-12-18: Antigravity builds on Gemini Helium
Owner: Helium is a more efficient Gemini model. `TIERS["antigravity"]["exec"]` is now `gemini-helium` (medium); it was `gemini-4-hydrogen`. Neon still plans, paints art, and stands in while Helium is out of quota. Argon stays banned. An issue tag `[model=gemini-4-hydrogen]` still picks Hydrogen. To undo, set exec back to `gemini-4-hydrogen`.

## 2026-12-18: a sign-in failure frees the issue and pushes the owner's phone
An Antigravity job (PLA-1494) stopped at the Google sign-in prompt after a CLI update. The lane counted the issue done, so it never ran again. Now a side-lane job whose log shows a sign-in failure frees its issue (`fx:ready`), marks the lane out until the next probe, and alarms the owner once: "<lane> needs sign-in". Every Mac alarm now also pushes the phone through ntfy (`phone_push.py`), as linuxbox alarms already did (owner 2026-12-18: "it should use ntfy to me when it can't auth").

## 2026-12-18: OpenCode builds on Muse Ember, Kimi stands in
Owner: "I want open code to try to use latest ember or braniac more than kimi". `TIERS["opencode"]["exec"]` is now `opencode/muse-ember-1.1-free` (it was Kimi on Go). `free`, the fallback while the exec model is down, is now Kimi. Hard planning stays on Kimi, and easy work stays on the brainiac/linuxbox local model. Ember free uses no Go quota.

## 2026-12-18: A main gate that gives up runs once more
A main gate gave up after 60 minutes under a load of 40 to 130, and main stayed unchecked until the next merge. Now a gate that gives up runs again once on the same commit (`main_timeout_sha`). A second timeout on that commit waits for a new commit, so a gate that always times out cannot loop.

## 2026-12-18: a new process in the worktree counts as builder activity

A Codex art builder wrote to /tmp and started a fresh ssh mesh job, yet logged no Cyrus event and changed no
worktree file. supervise.py woke Claude for "may be hung" after 66 min. The quiet clock now also resets when a
process starts in the worktree (`lsof` cwd + `ps etime`).

## 2026-12-18: Full-gate items in an issue are not builder items
Redgrain PR #9 failed three reviews on the issue item "Full `scripts/gate.sh` passes", and it reached the owner. Builders run targeted tests; the main gate runs the full gate after merge. Now `pr_lint.without_full_gate` drops spec bullets that ask for the full gate. The pre-check does not count them, and it ignores an unchecked full-gate line in the acceptance checklist. The reviewer and arbiter prompts get the spec without them.

## 2026-12-18: A locked screen is not a red main
The Redgrain gate passed every code step, but the screen locked during the app smoke ("UNVERIFIED 9 app smoke (no GUI session)"). The factory filed a red-main issue and paused merges. Now a gate whose only gap is that line files no issue and no alarm, and runs again in an hour. A gate with any FAIL step is still red.

## 2026-12-19: The stall mail names a locked screen and has no local link
The Redgrain stall mail sent the owner phone to http://127.0.0.1:3457, which only opens on the Mac, and it did not say why nothing moved. Now it says "On the Mac" in place of the link, and when the last main gate waited for an unlocked screen, it says so first.

## 2026-12-19: an unchecked acceptance item that says why it cannot be met does not block the PR
Redgrain PR #4 failed the pre-check twice on acceptance item 6. The item was unchecked, said the full gate runs on main and not on the PR, and the pre-check still blocked it. Now an unchecked item with `cannot be met: <reason>` (or `can't be met` / `cannot be satisfied`) passes the pre-check, with no evidence item needed. A bare `cannot be met` with no reason after it still fails. Picked reading (PLA-1526): pass here, not a trip to the arbiter. The pre-check is deterministic and cheap; the LLM review that follows still judges whether the reason holds, and the arbiter still decides after repeated review fails. Undo: remove `CANNOT_BE_MET` and its `continue` in `acceptance_findings` in `pr_lint.py`.

## 2026-12-19: Agent cards show the tool and its command
The status page showed the last raw line of a Claude session log, such as "- **timeout**: 590000" or "[object Object]". Now `card_line` shows the last response text, or the last tool with its description, command or first plain parameter.

## 2026-12-19: A test run never starts a real gate
After #46, `test_gate_that_gives_up_stops_its_session` reached the real Popen and started the real Riveting gate on each suite run: Pegforge simulator tests ran at 100%+ CPU with no change on main. Now `tests/conftest.py` points the main gate tree, log and done file at a temp dir, and the two give-up tests mock Popen. `NoRealGateTest` guards it.

## 2026-12-19: A replay builder cannot reach the merged answer
The replay clone was made with `git clone --shared`, so every later commit was readable, and the session logs show that builders read or cherry-picked the merged PR in most runs. A logged-out gh config did not help: gh's git helper still found the token in the keyring. All replay results before this change are invalid. Now the clone holds only the history up to the base commit, and bubblewrap hides the factory home, the login and old sessions; without bubblewrap a replay stops. Most tasks also tested names that the issue never gives, so `replay_show_tests` gives the tests to the builder; grading still uses the PR's own copy. A run where the builder tool itself fails is not counted.

## 2026-12-19: A red-main fix PR stays open when the same commit goes green on a rerun
A commit went red on a timing test, then green on a rerun with no change. The factory closed the fix PR and its issue, so the fix was lost, and the same test made main red again 12 hours later. Red then green on one commit means a flaky test. Now, when such a rerun is green and a fix PR is open, the PR and its issue stay open and go through review; other merges continue. A green gate on a different commit, or a red with no fix PR, closes as before.

## 2026-12-19: Mail comes from the title, not the Linear user name
Mail for every project still came from `FACTORY_NAME`, the name of one project's Linear user. The sender is now `FACTORY_TITLE` (default "Forgewright"), like the status page and the daily mail subject. `FACTORY_NAME` is only the Linear user name.

## 2026-12-19: No mail per PR and no "all done" mail
Owner: too many mails. A PR that starts to wait for the owner now gets only its `needs-owner` label, and the daily report lists it for every project. Linux keeps its popup and phone push. The "all done, main is green" mail is gone, because the supervisor uploads TestFlight builds without a request. Alarms (stall, sign-in, disk, broken CLI, a builder's question) still go out at once.

## 2026-12-19: A bad supervise entry is reported, not dropped
A new lane was listed in `FACTORY_SUPERVISE_REPOS` as `owner/repo`, not `repo:state-x.json`. The parser dropped it in silence, so the lane had no daily retro, no lessons file and no stuck-PR check. None of its first 28 reviewed PRs passed at the first review. Now `supervise.py` reports such an entry as a problem.

## 2026-12-19: A locked-screen gate ends an earlier code red
Main went red on a benchmark step. The next gate passed every code step, but the screen was locked, so the app smoke was UNVERIFIED. The old red stayed, and merges stayed paused all night. Now a locked-screen gate closes the red issue and clears the red, unless the red was an app smoke failure (`main_red.smoke`), which only an unlocked screen can clear. Undo: drop the `red` lines in the `gui_wait` branch of `main_gate()`.

## 2026-12-19: A follow-up about the factory is not a product card
The arbiter filed two follow-ups that change the pre-check as cards in a product lane. Builders there cannot read the factory code (denied), so both ended with no PR and sat In Progress. Now `file_followups` skips a follow-up whose title starts with "Factory" or that names the pre-check, `pr_lint` or `review.py`, and logs it. Factory faults are fixed in this repo. Undo: drop the `FACTORY_FOLLOWUP` check.

## 2026-12-19: A follow-up that only merges or gates is not filed
Arbiter follow-ups such as "Merge PR #15", "Run scripts/gate.sh (full) on main" and "Record that PR #15 was closed" became seven docs-only PRs in one lane, and most failed review, because a builder cannot merge or gate main. The factory does both. Now `file_followups` skips such titles (`PROCESS_FOLLOWUP`) and logs them. Undo: drop that check.

## 2026-12-19: A live fix builder silences its supervise alarm
The 15-minute check woke a supervisor for a red main 14 minutes after review.py had sent the fix, and for a needs-owner PR whose fix round had run for 48 minutes. Both were already moving. Now `find_problems` skips a red main whose issue has a live builder, and a needs-owner PR whose issue has one. A hung builder still shows by its LONG_RUN line. Undo: drop the two `live` checks.

## 2026-12-20: Follow-ups wait for the real merge
The arbiter approved a PR while main was red. The merge had to wait, but its follow-ups were filed at once with the text "PR #26 is merged". The PR then went back to review, and three builders started from a main without that code and ended with no PR. Now `escalate` keeps such follow-ups in `held_followups`, and `file_held_followups` files them on the first pass after the merge, or drops them if the PR is closed. Undo: file them in the `merge_paused` branch again.

## 2026-12-20: More titles count as factory process
The 2026-12-19 filter knew only the exact words "Run scripts/gate.sh". Eleven open cards such as "Run full gate with GUI session", "Run the packaged smoke checks" and "Close PR #15" passed it. Each one costs a builder session and a docs-only PR, and a builder cannot unlock the screen. `PROCESS_FOLLOWUP` now knows these forms too. A card that adds or extends a check is still filed. Undo: restore the shorter pattern.

## 2026-12-20: A Stop hook runs the PR check before a builder finishes
Builders are told to run `pr_lint.py`, but 125 of 1,226 failed reviews in five lanes were still small PR mistakes that it finds, and each one cost a fix round. Now `stop_lint.py`, a Claude Code Stop hook in the user settings, runs it when a Claude builder with a ready PR wants to finish, and sends it back with the findings, 3 times at most. It runs no tests, and does nothing outside `~/.cyrus/worktrees` or for a draft. Other builders do not have it; the review still runs the same check. Undo: remove the hook from `~/.claude/settings.json`.

## 2026-12-20: The arbiter never merges a PR with red checks
On its second look the arbiter could not ask for a fix: `final_decision` turned "fix" into "merge". Redgrain PR #43 was merged that way although the arbiter wrote that it could not merge, because three tests failed. Main went red and the PR was reverted. Now the arbiter reports `breaks_main`. Such a PR gets up to 3 arbiter fix rounds and then goes to the owner. Other second-look fixes still merge with a follow-up. Undo: remove `breaks_main` from `final_decision`.

## 2026-12-20: A benchmark on a busy Mac does not turn main red
Redgrain's benchmark reports UNVERIFIED when it is over budget while other jobs load the Mac, and the gate then exits with an error. The factory read that as a red main, which files an issue and pauses merges with no code fault. Now a gate with that result and no FAIL line is handled like a locked screen: no issue, and it runs again in an hour. Undo: remove `bench_wait`.

## A body-only fix round readies its PR

A pre-check blocker can sit in the PR body only. The side-lane fix round then edits the body and makes no commit.
Before, the factory asked the owner and the PR stayed a draft; the body re-review runs only on ready PRs. Now a
no-commit fix round after a pre-check fail marks the PR ready, so the body re-review runs.

## 2026-12-20: Low disk space logs what uses memory
The Mac disk fell from 45 to 2 GB free in about an hour at a load near 300, then came back without a cleanup. No log showed the cause; swap is a guess. Now each cleanup that starts under 25 GB free also logs the swap in use and the six programs with the most memory. Undo: remove `memory_line`.

## 2026-12-20: An issue with unsaved work is never closed as "already fixed"
PLA-1604 said "work remains incomplete", but also "0 failed" and "No PR exists". The closer read that as "nothing to do", and the close deleted the worktree with the unsaved sprites. `already_fixed` now also looks at the worktree: with unsaved files or local commits, the issue stays open and `rescue_stuck` hands it on. Undo: remove the `work_left` check in `already_fixed`.

## 2026-12-20: Pre-check fails do not use review rounds
Redgrain PR #60 failed only the pre-check (PR body paperwork) three times and went to the owner. Now a pre-check fail does not count toward `MAX_ROUNDS`; after more than `PRECHECK_MAX` (6) of them the PR still goes to the arbiter, so it cannot loop. The first dispatch now carries `PR_LINT_RULE` and the lessons pointer (`DISPATCH_RULES`), as fix rounds did. `pr_lint` counts only top-level Acceptance bullets: a nested bullet is detail. Undo: `fail_rounds`, `DISPATCH_RULES`, `BULLET`.

## 2026-12-20: Fixes from the Astra 6.3 and Gemini Neon reviews
The owner asked two outside models to review Forgewright. A Sonnet checker read each finding against the code; real ones became PLA-1608 to PLA-1621 and were fixed test first (#73 to #84):
- A failed `gh pr list` is no longer "no PR" (fix rounds were dropped, worktrees removed); pushes use `--force-with-lease`.
- Merges pin the reviewed head (`--match-head-commit`); `gate:owner` is checked in `merge()`; an arbiter answer without a boolean `breaks_main` is unreadable.
- A red-main fix with its key only in the PR title is not paused; `work_left` treats a git failure as work left.
- Acceptance FAIL lines survive the targeted-test rewrite of the PR body.
- A side-lane worktree is kept when its leftovers cannot be committed.
- One error in the merge loop no longer loses the pass's state; state is written atomically; a failed merge keeps an owner approval queued.
- Learning score counts every reviewed issue; pre-check fails split into paperwork, tests and other; the over-cap warning prints once; the newest lessons are kept under the cap; Mac side-lane builders get builder lessons.
- While main is red, a gate on an old commit is stopped when main moves on.
- GitHub backend: `Refs`/`BLOCKED` PRs do not close their issue; queued approvals merge only on a passed review; a planner crash restores `fx:plan`; arbiter follow-ups survive a failed merge.
- Stored pids are checked by start time before a stop; crash retry skips live, restarted and owner-held issues; one idle-stop comment per issue.
Left for the owner: PLA-1615 (reviews as background jobs, outside the lane lock). Low-value findings are listed in the review notes, not fixed.

## 2026-12-20: Reviews run as a background job
A review ran inside the pass and held the lane lock: targeted tests (up to 30 min each), then a model review, then
maybe the arbiter. Later passes stopped at the lock, so no builder was collected, no work was dispatched and no
passed PR merged, for 30 minutes or more. Now a pass starts one review job per lane (`review.py --review-job`), as
the main gate does, and later passes go on. The job never writes the lane state file. It writes the state values it
changed (base and new) to its own result file (one per PR head), and the next pass merges them on top of its own
changes (`merge3`: lists keep counts, removed keys stay removed, a value both changed keeps the pass's). The job reads
`main_red` from the lane file before a merge, so it never merges into a main that turned red while it ran. Merges and
heal skip the PR under review. A job past `REVIEW_JOB_LIMIT` (4 h) gets SIGTERM; its finally blocks remove the
worktree and write a partial result, and its PR gets an error status, so it is reviewed again. After 2 stops on one
head the PR goes to the owner (`needs-owner`). `pr_tree` raises when fetch or worktree add fails.
Undo: `FACTORY_INLINE_REVIEW=1` in the environment or `factory.local.env` (read each pass) reviews inside the pass again.

## 2026-12-20: A title-only issue gets a builder that chooses a meaning
PLA-1625 had a title and no description. The router called it easy, two small-model builders stopped with "Blocked", and the wake between them only said "follow the issue description". Now the first dispatch adds `TITLE_ONLY` (use the title as the request, look for earlier work like it, state the reading in the PR) and never uses the easy model for such an issue. A later wake carries the same text. Undo: remove the `TITLE_ONLY` block in `dispatch`.

## 2026-12-20: Word checks read the issue's own text, not the factory's rules
Since #79 the first dispatch adds the PR rules to the issue. The rules say "a new sound has an audio file" and "the same creature's other poses". So `sound_guard` failed a wording-only PR for "no audio file", the builder added a sound nobody asked for, and the PR then waited for the owner. The same text made `is_art_issue` true for each dispatched issue, which moved Claude fix work to the art model. `sound_guard`, `keyword_label` and `is_art_issue` now read `spec_text` (the description without tags and rules). Undo: read `description` again in those three functions.

## 2026-12-20: A PR cannot push the lessons file over its size cap
Two builder PRs added lines to a lessons file. It passed the 2,000-character cap, so builders lost lessons for most of a day. Only the log said so. Now `pr_lint` (and so the pre-check) fails a PR that leaves the planner and builder sections together over the cap. Undo: remove `lessons_findings`.

## 2026-12-21: Listening clips leave the worktree before it is removed
An issue asked for one recording per theme, for the owner to hear before the merge. The builder made them in `.factory/out/`, which git ignores. The factory then removed the worktree, so the clips were lost and the PR waited for an owner who had only the raw sound files. Now `run_side` posts each `.m4a` from `.factory/out/` on the issue first (Linear only), and names each audio file it could not send. Undo: remove `post_clips`.

## 2026-12-21: Reviews start with the oldest PR, and unsent sounds do not fail one
A lane runs one review job at a time, and `gh` lists the newest PR first, so newer PRs took each free job and an older ready PR waited. Now the pass reads PRs in `fix_round_order`. The same PR had failed two reviews because "the owner has not received the sounds", which no builder can do. The review prompt now says that the factory posts changed sounds after a pass and holds the PR for the owner; a recording that the issue asks for must still exist. Undo: loop over `prs` again, and remove the "cannot send files" lines in `prompt`.

## 2026-12-21: A ready PR in the review queue is not a stuck PR
A lane reviews one PR at a time. A fixed PR waited 33 minutes behind older PRs, and `supervise.py` woke a supervisor for a queue that moved. Now a ready PR may wait up to 120 minutes (`REVIEW_QUEUE`) while a review runs in its own lane. With no review running, the 30-minute alarm stays. Undo: remove `busy` in `find_problems`.

## 2026-12-21: A PR on a merged base branch moves to main
Two PRs were opened on another PR's branch 40 minutes after that PR merged. `merge()` moves only the PRs that are open at that time, so both kept the old base, and a merge would have missed main. Now each pass moves a PR to main when its base branch has a merged PR and no open PR. Undo: remove `retarget_merged_bases`.

## 2026-12-21: A gate that only needs the screen waits for the screen
One lane's main gate passed every code step, but its app smoke needs an unlocked screen. The factory ran the full gate again each hour of the night (15 to 25 minutes each time) with the same result. Now that commit waits until the screen is unlocked, and the log says so once an hour. A new commit still gets its gate at once, because its code steps are not checked yet. Test: `GateHostFaultTests.test_locked_screen_gate_waits_for_the_screen_on_the_same_commit`.

## 2026-12-21: A failure kind names the cause, and three checks replace a review round
The old kinds ("tests", "ui", "other") named the area of a fail, not what to fix. In a week of failed reviews the largest groups were claims with no proof, tests that prove too little, and parts that were not built. `fail_kinds` now names the cause first and also reads unmet criteria. `KINDS_SINCE` stops a comparison of old and new names.
Checks added to `pr_lint`, each from real fails:
- A card that wants something on a screen and asks for screenshots needs a changed screen file. Two PRs had only the data layer and failed five LLM reviews. Replayed on 139 merged PRs: no false finding. `No screen change: <reason>` in the PR body is the way out.
- A bold `**Acceptance:**` line counts as an Acceptance heading. Those cards skipped the checklist.
- A failed run belongs to the commit named next to it. A PR failed for a report about an old, fixed failure.
Not built: checks for causes seen on one or two PRs. The new kinds show in a week which check is worth it next.

## 2026-12-21: One long `swift test` at a time on the Mac
Level-solver tests use 3 to 5 cores for 10 minutes. Two builders ran them together at normal priority, and timing tests in a main gate failed twice for that reason. `mac/swift` (a wrapper beside `mac/xcodebuild`, first in the builders' PATH) lets one long run at a time through, at low priority. A run is long with no `--filter`, or with a filter that names a solver or probe test. A quick filtered run waits 2 minutes at most. A run whose wait ends still runs, so a wait never looks like a failed test. The main gate and the factory's own test runs do not wait.
Load spikes above 200 have another cause that is not measured yet (the solver runs alone give about 55).

## 2026-12-21: The Xcode wrapper does not wait for its own parent
Builders ran `lockf mac-xcode.lock sim-test.sh`. The wrapper inside then waited for a lock that its own parent held, until the watchdog killed the run, and the builder started the same command again. `mac/xcodebuild` now looks at its parent commands: a `lockf` parent on the same lock is the holder, so the run starts at once. The watchdog stays for the other case (one run holds the simulator lock and waits for the Xcode lock, and a second run does the reverse).

## 2026-12-21: Whole builder reports, and a warning when a fix round fails for the same kind of problem
- On Linear projects the factory kept the last 2500 characters of a side lane's log as the PR body. Tool warnings and long reports pushed out the head SHA and the checklist heading, and the pre-check then failed the PR for them. `whole_report` now drops the tool warnings and progress talk and keeps the report whole (24000 characters at most). Builders put it between `BEGIN PR REPORT` and `END PR REPORT`.
- A fix round saw only the newest review. In 4 days, 72 of 177 fix rounds failed again for the same kind of problem. `repeat_note` names the kind when the last two reviews share one, shows the open points of the earlier review and asks for the cause first. It says nothing when the shared kind is only "other".
- `pr_lint.py --report FILE` checks a report before a PR exists. A run with no PR body now says that the body was not checked: a clean run looked like a full pass.
- Judge it after a week by the share of fix rounds that fail again for the same kind.

## 2026-12-21: Minor findings alone do not fail a review
The review prompts never said what a fail needs. In a week three PRs failed for one minor finding: a missing checklist line, a stale line in a report, a missing matrix row. Each cost a fix round and a second review. Now `VERDICT_RULE` is in both prompts, and `parse_verdict` turns a fail into a pass when every finding is minor and every criterion is met. An unmet criterion still fails. The minor findings stay in the review comment. Undo: remove `VERDICT_RULE` and the `elif` in `parse_verdict`.

## 2026-12-21: A partial draft goes back to its builder, not to review
A builder that ran out mid-issue wrote "This is a partial implementation ... Keep this PR in draft." Heal's forgotten-draft rule marked it ready anyway; the half-built PR failed three reviews in a row. Now a forgotten draft whose body says partial (`PARTIAL_DRAFT`) gets one comment on its issue that asks the builder to finish every item, once per head. Other forgotten drafts are still marked ready. Undo: remove the `PARTIAL_DRAFT` branch in `heal_prs`.

## 2026-12-21: simctl app commands wait for a running Xcode test
A builder took screenshots with `simctl install`, `launch` and `terminate` on the test simulator while a main gate ran its UI tests there. The app under test stopped, four launch tests failed and main turned red with no fault in the code. `mac/xcrun` now makes these commands wait while the Xcode lock is held, and refuses them if the wait ends. Reads and screenshots do not wait. Not covered: a test that starts in the middle of a builder's recording can spoil the recording. That builder records again.
The `lockf` parent check in `mac/xcodebuild` missed a `lockf` call with no options. Both wrappers now see it.

## 2026-12-22: Mac builders may not wait on background jobs either
**Why:** a Cyrus builder started its tests in the background, armed ScheduleWakeup and ended its turn. Cyrus ended
the session; the test run died and the work stayed uncommitted. DR-420 banned these tools only in the GitHub lane.
**Change:** `review.py` adds Monitor and ScheduleWakeup to `disallowedTools` of every repo in Cyrus `config.json`.
**Undo:** remove `ban_background_waits_in_config()` from the cleanup step.

## 2026-12-22: a second no-PR end moves the issue to Claude
**Why:** a Codex builder found the cause twice, then stopped with no PR each time; the supervisor moved it by hand
(also 2026-12-13).
**Change:** `review.py` counts no-PR ends per issue (`no_pr_takeover`); on the second, a non-Claude issue is retagged
to Claude and woken.
**Undo:** remove the `no_pr_takeover` branch in the idle loop.

## 2026-12-22: the pending mark is no verdict for a fix round
**Why:** a merge from main was pushed while a review ran; the FAIL landed on the old head and the new head held only
the factory pending mark, so a draft PR sat with no fix round.
**Change:** `fix_status` skips a head status whose description is `PENDING_MARK` and uses the last review verdict.
**Undo:** remove the `PENDING_MARK` check in `fix_status`.

## 2026-12-22: a rescue that moves work to Claude rewrites the description
**Why:** the second rescue's comment said `[agent=claude]`, but the description kept `[agent=codex]`, and Cyrus picks the
runner from the description. Codex ran again, waited on the simulator lock and stopped with no PR.
**Change:** `rescue_stuck` sets `to_claude(description)` when `rescue_agent` picks Claude for a non-Claude issue.
**Undo:** remove the `rescue_desc` call in `rescue_stuck`.

## 2026-12-23: review waits while a side-lane builder still runs
**Why:** a side-lane builder opened its PR, then recorded and attached the animation video. The review started in
between, failed on "no screen recording", and cost a fix round (PR #139; the same on PR #126).
**Change:** `needs_review` gets `busy=builder_busy(...)`: a live Cyrus session or an active side-lane job on the key.
**Undo:** pass `session_running(live, pr_key(pr))` again in the review loop.

## 2026-12-23: GitHub follow-ups start in `fx:plan` so local builders get a step plan
**Why:** `gh_issues.create_issue` labeled every new issue `fx:ready` + `owner:local`, so arbiter-filed follow-ups
skipped `plan_github()` and went straight to the local model with no step plan (2/3 first-try pass with step plans vs
0/2 without).
**Change:** `gh_issues.create_issue` uses `fx:plan` for normal issues and keeps `fx:ready` only for `priority == 1`
(urgent red-main fixes).
**Undo:** revert `state` to `"fx:ready"` in `gh_issues.create_issue`.

## 2026-12-24: supervise counts a held Antigravity builder as live
**Why:** an Antigravity fix round ended at 10:29:48 and review.py pushed it at 10:31:24. A supervise tick between
saw no worktree process and woke a supervisor for "draft untouched, no live builder" (false alarm).
**Change:** `held_builders(states)` adds each lane's `state["agy"]` key to `live` in `mac/supervise.py`.
**Undo:** drop `held_builders(states)` from the `live` line in `main()`.

## 2026-12-24: a second OpenCode crash in 12 hours holds the model 6 hours
**Why:** the free OpenCode model crashed every real session ("Recursive JSON schemas are not currently supported", a
tool-schema error) but passed the plain "Reply with: ok" probe, so after each 10-minute hold the factory routed to it
again: 3 builder starts lost in 9 hours on one lane, more on others.
**Change:** `mark_crashed` keeps crash times per model in `state["oc_crashes"]`; a second crash within 12 hours sets
`model_down` to 6 hours.
**Undo:** use `DOWN_SECS` for every crash in `mark_crashed`.

## 2026-12-26: probe timeout pauses routing without a "CLI is broken" alarm
**Why:** a one-off 180s Codex API timeout emailed "codex CLI is broken" even though the CLI worked immediately after.
**Change:** `probe()` in `review.py` returns `(False, None)` on `subprocess.TimeoutExpired`, matching DNS/network
outages: routing pauses for the 30-minute probe cache without alarming the owner. `OSError` still raises an alarm.
**Undo:** catch `(OSError, subprocess.TimeoutExpired)` together and return `(False, str(e))` in `probe()`.

## 2026-12-26: a lane reads OpenCode crashes from the last 12 hours
**Why:** a new lane started with empty state and missed a free-model crash 4 hours old (outside the 1-hour read
window) that held the model 6 hours on every other lane, so its first issue crashed and lost a builder start.
**Change:** `refresh_crashes` calls `opencode_crashes(..., window=12 * 3600)`, the span `mark_crashed` counts.
**Undo:** drop the `window` argument in `refresh_crashes`.

## 2026-12-26: a third OpenCode crash in 24 hours holds the model 24 hours
**Why:** the free model's tool-schema crash ("Recursive JSON schemas are not currently supported") came back after
each 6-hour hold: crashes at 22:35, 07:36 and 11:25 lost three builder starts on three lanes.
**Change:** `mark_crashed` keeps crash times for 24 hours; three in 24 hours set `model_down` to 24 hours.
`refresh_crashes` reads the last 24 hours of the Cyrus log.
**Undo:** use the 12-hour window and drop the 24-hour hold in `mark_crashed`.

## 2026-12-27: changed app art needs a screenshot
**Why:** a PR swapped six creature images and wrote `No screen change`; the review failed it. An older art PR with no
screenshot failed three reviews. Replayed on 60 merged PRs: that one hit, no false finding.
**Change:** `pr_lint.screenshot_findings` flags an image under the app folder when the PR body has no image link, even
with a `No screen change` line.
**Undo:** drop `APP_ART` in `pr_lint.py`.

- 2026-12-28 — `agy_off_until` (owner switch, "YYYY-MM-DD HH:MM" local, in factory.local.env): the factory leaves Antigravity alone until then. It counts as a quota reset (no probe, cards move to Claude), and an Antigravity head falls back to Claude. The owner keeps the quota for interactive sessions.

- 2026-12-28 — `pr_lint.related_test_findings`: when a PR changes an app Swift file, every existing XCTest class that
names a type declared there must appear in the PR body (or the whole target ran). A game PR changed a scene's cue
alphas, ran only its own tests, and an old test turned main red. Builder-side only (not the pre-check), so it does not
add review fix rounds. **Undo:** drop the call in `pr_lint.main`.

- 2026-12-28 — `skills/supervisor`: the supervisor skill moved from one owner's private folder into the repo. The old
one listed five lanes by name while the install ran eight, and it fit only Linear on a Mac. It now finds the lanes from
`projects/*.toml` or `FACTORY_SUPERVISE_REPOS`; an owner's own rules live in `supervisor.local.md` (Git ignores it).
`tests/test_supervisor_skill.py` fails when the skill names a script or setting that does not exist. **Undo:** delete the
folder, the test and the `.gitignore` line.

- 2026-12-28 — `release_upload` rolls over to `playtest-media-2`, `-3`, ... when a release is full. GitHub takes 1000
files per release; at the limit every PR image and playtest GIF failed to upload, and reviews failed on the missing
evidence. Old links stay valid. **Undo:** upload to `PLAYTEST_RELEASE` only.

- 2026-12-28 — GitHub: a side-lane build that died on a model error goes back to `fx:ready` for its one retry. It stayed
in `fx:building`, which no queue reads, so the card waited for the 3-hour supervisor check. A fix round that dies this
way goes to Claude. **Undo:** remove the `set_state` and the `BACKEND` test in the retry branch of `_reap_side_job`.

- 2026-12-28 — `owner_text.py` (GitHub): a PR that needs the owner gets one comment with why, the pictures, sounds and
video to look at, the open points, and how to answer. The answer works on the PR or the card: `merge`, or any other
words, which become a Claude fix round (before, only `merge` on the card was read and other words were dropped). PR
bodies start with `In short:`, a check count and the media; long comments, reports and step plans fold into `<details>`,
so agents still read all. An arbiter merge reads the conflict state fresh, so a conflict goes to a fix round and not to
the owner. Linear text is unchanged. **Undo:** drop the `owner_text` calls and `github_owner_answers`.

- 2026-12-28 — GitHub: the owner's approval closes the card when each `BLOCKED:` line of the PR waits only for the owner's
own check. The builder writes `Refs` for a blocked PR, so an approved and merged sound PR still asked for the owner.
A line that names unfinished work keeps the card open. A second approval in the same pass is not kept.
**Undo:** remove `waited_only_for_owner`.

- 2026-12-28 — `owner_held` no longer holds `"Decide ..."` cards whose description says `"Do not ask the owner"` (auto-filed PR
follow-ups) unless they carry `owner:human`. Follow-ups titled `"Decide whether ..."` were silently skipped by `github_queue`
and sat in `fx:plan` until the 3-hour supervisor check. **Undo:** remove the `"do not ask the owner"` check in `owner_held`.

- 2026-12-29 — The Mac supervise check reads each builder's newest Linear agent session update (`linear_activity`) before
it calls a long builder hung. OpenCode builders log nothing to Cyrus, and a builder that waits for the simulator lock changes
no file, so a working builder woke a supervisor twice in two days. A failed Linear call returns `{}` and the check works as
before. **Undo:** drop the `linear_activity()` argument to `quiet_issues` in `main`.

- 2026-12-29 — `github_prompt` now tells adversarial reviewers that autonomous builders cannot listen to audio, playtest by
hand, or post to the owner inbox (the factory holds audio and owner-gated PRs after a pass, matching the Linear prompt);
and `evidence_images` falls back to `https://github.com/<repo>/raw/<sha>/<path>` when release upload fails so committed
PNGs still render inline in PR bodies instead of failing review on missing embeds. **Undo:** remove the prompt sentences
and restore the `failed` text in `evidence_images`.

## 2026-12-29: Accept singular no-screen-change claim

The PR lint accepts `No screen change: <reason>`, but the review guard only accepted the plural form. The guard now accepts both forms, also as a list item (the form that failed a product PR). The reviewer still checks the claim against the diff; a real screen change still needs screenshots.

## 2026-12-29: Reviewer prompt: existing sound files need no new audio

A spec said "use the existing sound files; a review must not ask for one", and a model reviewer still failed the PR for "no audio file" because the prompt told it to. `sound_guard` already skips such specs; the prompt now says the same. **Undo:** remove the sentence after "haptics or code alone are not a new sound."

## 2026-12-29: A stopped main gate also stops its child process groups

A main gate stopped because main moved on kept running: GNU `timeout` puts itself in a new process group, so `killpg` on the gate's shell left `timeout` and the gate script alive in the shared gate tree, queued for the simulator lock. `stop_gate` now sends SIGTERM to each child's group, then the gate's group. **Undo:** call `os.killpg(gate["pid"], ...)` only.

## 2026-12-29: A follow-up only the owner can do pushes the owner's phone

A follow-up titled "Owner: check ... in play" (play on a device, judge feel) became a builder card. No builder can play on a device, so it took four failed reviews and a hand merge. `file_followups` now sends such a follow-up (title starts `Owner:` or text says "on a device") to the owner's phone and files no card. **Undo:** remove the `OWNER_FOLLOWUP` check.

## 2026-12-29: The waiting mark does not stop heal from readying a draft

A builder opened its PR ready, the factory put the "review pending" waiting mark on the head, then the PR went back to draft. Heal read the mark as a review status and left the finished draft untouched for 37 minutes. `heal_prs` now counts the head as reviewed only when its newest status is not the waiting mark. **Undo:** pass `bool(ps)` to `forgotten_draft` again.

## 2026-12-30: A tool-schema crash holds the model a week

The free cloud model crashed on every start for six days ("Recursive JSON schemas are not currently supported"). The 10-minute to 24-hour crash holds ran out and each next card crashed again. `refresh_crashes` now holds a model seven days after such a crash. **Undo:** remove the `SCHEMA_CRASH` call in `refresh_crashes`.

## 2026-12-31: The nightly gate files no card while main is red

The main gate found main red and filed a fix card. Later that night the nightly gate failed on the same commit and filed a second card. The fix merged first, so the second builder had nothing to change and ended twice with no PR. `nightly` now files no gate.sh card while the state holds an open red-main card. **Undo:** remove the `main_red` check in `nightly`.

## 2026-12-31: Refresh open PRs after a review job ends, and do not re-review a pending arbiter fix

A review job ended mid-pass and converted its PR to draft with an arbiter fix queued. `heal_prs` still saw the pass-start snapshot (`isDraft=False`), re-reviewed the same head, and sent it straight to `needs-owner` before the fix lane could run. `run_pass` now refreshes `prs` whenever `review_job_step` collects a finished job, and `heal_prs` skips `rereview_due` while `arbiter_fix_pending` is true. **Undo:** remove the `fetch_prs()` refresh after `review_job_step` and the `arbiter_fix_pending` guard before `rereview_due`.

## 2026-12-31: Allow tracked .import edits when the spec names .import

A card asked to set `loop=true` in tracked `.ogg.import` sidecars without changing the audio files. `pr_lint.py` flagged them as stray sidecars, trapping the PR between the pre-check and the reviewer until the arbiter had to force-merge. `pr_lint.lint` now skips the stray-sidecar finding for modified (not newly added) `.import` files when `spec` mentions `.import`. **Undo:** remove the `spec_wants_import` check in `pr_lint.lint`.

## 2027-01-01: Drop OpenCode Go defaults and bias general builds toward local/free OpenCode

Fifty days of factory logs showed paid OpenCode Go (`opencode-go/kimi-k3.1-pro`) handled only 13 reviewed cards, while local Glimmer (63% first-try pass) and free `opencode/deepseek-v4.1-flash-free` (85% first-try pass) outperformed it at zero cloud cost. With lower Claude and Codex subscription capacity, the owner wants Claude and Codex focused on planning, reviews, hard/art cards, and rescues instead of routine coding. `TIERS["opencode"]["plan"]` now uses the local model, `TIERS["opencode"]["free"]` uses `opencode/deepseek-v4.1-flash-free`, and `routing.balance` gives `opencode` a `-1` load bias so it absorbs two general builds before spilling to Codex. **Undo:** restore `opencode-go/kimi-k3.1-pro` in `review.TIERS["opencode"]` and remove the `-1` bias in `routing.balance`.

## 2027-01-01: Learn general-pool routing from outcomes, speed, pacing, and subscription cost

Static pool rules kept Antigravity out of general builds even on an Ultra subscription and did not adapt when a model improved, slowed down, or hit quota. `routing.balance` now scores each healthy pool candidate (including `antigravity`) from a rolling 28-day scorecard in `state.json` (`builder_outcomes` and 7-day `quota_hits`): Laplace-smoothed first-try pass rate, takeover/hang penalty, median build speed, configurable subscription cost weights (`route_cost_weights`, default `opencode` 0.0, `antigravity` 0.30, `codex` 0.55, `claude` 0.85), 24-hour pacing for paid lanes so Ultra quota lasts the week, active load, and automatic trial exploration when a model upgrades or sits idle for 7 days. `mac/status.py` shows the 28-day routing scorecard under the project table. **Undo:** remove `antigravity` from `routing.DEFAULT_POOL` and restore load-only selection in `routing.balance`.

## 2027-01-01: Tap Antigravity Ultra's separate weekly Claude Opus and Sonnet quota

The owner's Antigravity Ultra subscription includes a separate weekly quota for `Claude Opus 5.5 (Medium)` and `Claude Sonnet 5.5 (Medium)` independent of the standalone Claude CLI limit. `TIERS["antigravity"]` now defines `claude_exec` and `claude_plan`, `routing.agent_config` parses spaced bracketed `[model=...]` tags without passing duplicate `--effort`, `agy_live_model` falls back to Antigravity's Claude bucket when both Gemini models are out of quota, `agy_claude_offload` paces up to 2 Claude builds per 24h onto Antigravity's Claude bucket (or unlimited when standalone Claude CLI is out of quota), and `run_reviewer` falls back to Antigravity's Claude bucket on a Claude CLI quota error. **Undo:** remove `agy_claude_offload` in `dispatch`, the quota fallback in `run_reviewer`, and `claude_exec`/`claude_plan` in `TIERS["antigravity"]`.

## 2027-01-01: A builder that waits on a lock is not hung

A builder's test runs waited over an hour on the shared simulator lock behind the main gate, and `mac/supervise.py` woke a supervisor for "may be hung". `lock_waiters` now counts a worktree whose `lockf` has no child process as waiting, like a queued session. A `lockf` that holds the lock has a child, so a hung test still shows. **Undo:** drop `lock_waiters` from the `queued` argument in `main`.

## 2027-01-02: An arbiter fix round that waits in the Cyrus queue does not go to the owner

The arbiter sent a fix plan for a PR. Cyrus queued the session behind 14 others, and after two hours `heal_prs` asked the owner, though no builder had started. Cyrus logs `Starting agent session` at once and `[event:session_started]` only when a slot frees; queue waits of 3 to 4 hours are normal under load. `queued_sessions` finds starts with no `session_started`, and `arbiter_fix_pending` then holds the owner ask up to `QUEUED_FIX_MAX` (12 hours). **Undo:** drop the `queued=` argument in `heal_prs`.

## 2027-01-02: A first fix round that waits in the Cyrus queue does not go to the arbiter

A review failed and the factory sent fix round 1 for an art PR. Cyrus queued the session, and after two hours `owner_due` sent the PR to the arbiter, which asked the owner, though no builder had started. The entry above covered only the arbiter's own fix rounds. `owner_due` now takes `queued` and waits `QUEUED_FIX_MAX` for a draft whose fix round still waits for a session slot. **Undo:** drop the `queued=` argument to `owner_due` in `heal_prs`.
