# Factory introspection plan

Status (2026-12-10): phases 1–3 and 5 are **not built** (no `events.jsonl`, no `introspect.py`). Built instead:
`cost.py` (Claude spend per issue, also in the daily report), and a **daily** form of phase 4 for GitHub projects:
`supervise_gh.py` runs a retro that updates the project's `lessons_file` (fed to the planner and plan checker).

Goal: the factory shows where it loses time and tokens to rework, and proposes fixes. The owner and the supervising Claude act on a short list; they do not read logs.

## Questions it must answer

1. **Rework:** which issues needed fix rounds, how many, and why (the reviewer's finding text)?
2. **Cost:** how many tokens and how much wall time did each merged PR take, split by first build, fix rounds and reviews?
3. **Model fit:** for each kind and difficulty, which builder model passes first review most often, at what token cost?
4. **Repeat failures:** which finding types come back across PRs (for example "no test run", "peg in player text", "art does not match")? Each repeat is a missing rule in AGENTS.md, the issue template or the review prompt.
5. **Slowness:** where does the wall time go: waiting for the simulator lock, long review passes, reviews with no verdict, sessions that end with no PR, quota stops?

## Data we already have

| Source | What it gives |
|---|---|
| `review.log` | dispatch (issue, agent, model), review verdict and reviewer, fix rounds, arbiter, merges, gate runs, heal actions |
| `state.json` | router labels, fix-round counts, alarms |
| `~/.claude/projects/*cyrus-worktrees-PLA-n/*.jsonl` | Claude tokens per issue (`usage`: input, cache, output) |
| `~/.codex/sessions/**/*.jsonl` | Codex tokens per session (`total_token_usage`), `cwd` names the issue worktree |
| `~/.local/share/opencode/opencode.db` | opencode, exact: `session` table has `tokens_input`, `tokens_output`, `tokens_reasoning`, `tokens_cache_read`, `cost`, `model`, and `directory` (the issue worktree) |
| `~/.gemini/antigravity-cli/conversation_summaries.db` | Antigravity, exact: one row per run with `step_count`, `workspace_uris` (issue or review worktree), `status`, times |
| `~/.gemini/antigravity-cli/conversations/<id>.db` | Antigravity tokens, probable: `gen_metadata` protobuf blobs hold per-call counts (fields `1.4.1`–`1.4.10` look like input, cached, output and thinking tokens). Not yet confirmed. |
| GitHub statuses and PR bodies | review findings JSON, merge times |
| `main-gate.log`, `scripts/sim-test.sh` lock lines | simulator lock waits |

All four builders are covered. Antigravity is the weak one: steps and wall time are certain, tokens need the field check in phase 2. Antigravity also does most reviews, so its review cost matters.

## Phases

### Phase 1: event ledger (small)
- `review.py` appends one JSON line per event to `~/.cyrus/factory/events.jsonl`: `dispatch`, `review` (verdict, reviewer, duration, finding texts), `fix_round`, `arbiter`, `merge`, `gate`, `retry`, `timeout`. Keep `review.log` as it is.
- Test first: each event writer has a unit test for its line shape.
- Done when: a day of work gives one ledger line per action, with no parsing of free-text logs.

### Phase 2: per-issue rollup (small)
- `introspect.py` joins the ledger with token files by worktree path. One row per issue: builder model, kind and difficulty, first-review result, fix rounds, reviews with no verdict, tokens (build, fix, review), wall time from dispatch to merge, simulator wait.
- Output: `introspect.json` plus a short text summary.
- Antigravity tokens: confirm the `gen_metadata` fields by running one `agy -p` call of known size and comparing. If they do not match, report steps and wall time only and say so in the output.
- Done when: it reproduces the 2026-11-18 table in `DECISIONS.md` from the ledger, with token columns for Claude, Codex, opencode and Antigravity (or steps where tokens are missing).

### Phase 3: attention list (small)
Simple rules, no model. Each rule names the issue or PR and the next action:
- 2 or more fix rounds on one PR.
- More than 2x the median tokens for its kind and difficulty.
- A review with no verdict, or one longer than 10 min.
- Simulator lock wait over 10 min in one run.
- A model whose first-review pass rate falls 15 points below the best model for that kind (minimum 10 issues).
- A session that ends with no PR, or a question to the owner.

Shown in a new "Needs attention" box on the status page and in the 07:30 email. The supervise pass reads it first.

### Phase 4: weekly lessons (the learning loop)
- Once a week, one Opus call reads that week's failed-review findings and the attention list. It groups repeat findings and proposes at most 3 concrete changes: an AGENTS.md rule, a review-prompt line, an issue-template field, or a tier change, each with its evidence (PR numbers).
- It files one Linear issue titled "Factory lessons, week of …(owner)". The "(owner)" suffix holds it for the owner. Nothing changes until the owner approves.
- Done when: the owner gets one short issue per week with at most 3 proposals.

### Phase 5: automatic tuning (later, only after phases 1–4 prove useful)
- Let `balance()` prefer the model with the best first-pass rate per token for each kind and difficulty, within the owner's bans (no Sol or Astra) and quota.
- Do not build this until there are at least 4 weeks of ledger data and the owner asks for it.

## What we will not do
- No new paid tools or services.
- No dashboards beyond the status page and the daily email.
- No automatic edits to AGENTS.md, CLAUDE.md or prompts without owner approval.

## Cost
Phases 1–3 are plain Python over local files and add no model calls. Phase 4 adds one Opus call per week.
