# How Forgewright works (code name: grayfactory)

The architecture half of the blueprint. The build steps are in [setup.md](setup.md); both together, as one
file: [Forgewright-blueprint.pdf](Forgewright-blueprint.pdf).

grayfactory takes issues in and gives merged PRs out. One codebase runs on two hosts:

| | **Mac** (Linear backend) | **Linux box** (GitHub backend) |
|---|---|---|
| Tracker | Linear issues | GitHub Issues, `fx:*` labels are the state |
| Builder starter | Cyrus (on `@factory` mentions) | the factory itself ("lanes", one job per lane) |
| Timer | launchd, every 120 s | `systemd --user`, every 2 min |
| Live copy | `~/.cyrus/factory` | `~/.grayfactory/factory` |
| Status page | `status.py` (local web page) | `ghstatus.py` (JSON, shown in a local dashboard) |

There are two separate switches in `projects/<project>.toml`. `FACTORY_PROJECT` picks the file.

- `backend` = `linear` (default) or `github`. It sets the tracker and who starts the builders (Cyrus or lanes).
- `host` = `mac` (default) or `linux`. It sets the host jobs only: watchdog, simulator and Xcode cleanup, and mail.

Today the two switches go together (Mac + Linear, Linux + GitHub). They are not tied in the code.

## 0. How the work is orchestrated (controlled)

No process stays on all the time. A timer starts `review.py` every 2 minutes. One pass does one step of the work
for each card, saves `state.json`, and stops.

- **State** is kept in the tracker (Linear states, or GitHub `fx:*` labels), PR commit statuses
  (`factory/review`), and `<home>/state*.json` (jobs, fix-round counts, alarms).
- **Builders run detached.** On Linear, Cyrus runs them. On GitHub, the lanes run them, one job per lane, and
  their PIDs go into `state.json`. The next pass finds the result (a PR, a fix push, or no commit) and moves the card.
- **One pass at a time.** A file lock in `home` stops a second pass for the same project.
- **One process per project.** One timer for each project. `secondary = true` turns off the shared jobs
  (cleanup, mail flush, archive) in all but one instance.
- **A supervisor timer** (every 15 min) checks the passes from outside. See section 3.
- **The head model** plans, checks plans, arbitrates and supervises. It is Claude by default. Set `head` in the
  project file to `codex[:model]` or `opencode:<model>` to use another model (`head.py`).

## 1. One pass (`review.py main()`)

The timer starts one pass. A file lock stops two passes at the same time.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#fff1e0','primaryBorderColor':'#d2601a','primaryTextColor':'#2a1b12','lineColor':'#c0632a','edgeLabelBackground':'#ffe7cc','tertiaryColor':'#fff8f0'}}}%%
flowchart TD
    T[Timer: launchd / systemd, every 2 min] --> L{Lock free?}
    L -- no --> X[Stop]
    L -- yes --> C[Clean up: worktrees, held mail]
    C --> I[Read open PRs and issues]
    I --> B{Backend?}
    B -- linear --> D[dispatch: route each issue to a builder,<br/>Cyrus starts the session]
    B -- github --> P[promote_backlog -> plan_github<br/>Claude plans, Opus checks the plan]
    D --> S[Side lanes: run_side]
    P --> S
    S --> O[Owner comments]
    O --> G[Main gate on new main]
    G --> R[Review each new PR head]
    R --> M[Merge PRs that passed review]
    M --> H[heal + stall check]
    H --> W[Write state.json, end pass]
```

## 2. Life of one issue

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#fff1e0','primaryBorderColor':'#d2601a','primaryTextColor':'#2a1b12','lineColor':'#c0632a','edgeLabelBackground':'#ffe7cc','tertiaryColor':'#fff8f0'}}}%%
flowchart TD
    A[Issue in<br/>Linear or GitHub] --> PL[Plan<br/>GitHub: Sonnet plans,<br/>Opus approves/revises]
    PL --> RT[Route<br/>by kind, difficulty, quota]
    RT --> BU[Build<br/>Claude / Codex / OpenCode local /<br/>Antigravity]
    BU --> PR[PR opened]
    PR --> SC[Free scanners<br/>gitleaks blocks,<br/>others are notes]
    SC --> RV[Adversarial review<br/>other vendor than builder]
    RV -- pass --> MG[Merge when main is green]
    RV -- fail --> FX[Fix round<br/>same builder]
    FX --> RV
    FX -- rounds stall --> AR[Arbiter, read-only Opus:<br/>merge + follow-ups, or send back]
    AR --> MG
    AR --> FX
    MG --> GT[Main gate on new main]
    GT -- red --> RED[Urgent red-main issue<br/>for a builder]
    GT -- green --> OK[Done; close red issue]
    PR -. local build fails .-> RP[Re-plan finer,<br/>then escalate]
    RP --> BU
```

GitHub label states: `fx:backlog` → `fx:plan` → `fx:plan-review` → `fx:ready` → `fx:building` → `fx:review` →
`fx:merged`. Side states: `fx:needs-owner`, `fx:blocked`, `fx:paused`. `gate:owner` issues never auto-merge.

## 3. Nothing sits stuck

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#fff1e0','primaryBorderColor':'#d2601a','primaryTextColor':'#2a1b12','lineColor':'#c0632a','edgeLabelBackground':'#ffe7cc','tertiaryColor':'#fff8f0'}}}%%
flowchart TD
    ST[Supervisor timer<br/>every 15 min] --> CK[supervise.py / supervise_gh.py<br/>cheap script checks, 0 tokens]
    CK -- all flows --> Q[Quiet]
    CK -- card stuck --> CL[Wake a fresh headless Claude<br/>to fix it]
    CK -- owner is the holdup --> PH[phone_push.py<br/>ntfy push to the owner]
    RL[review.py heal] --> FIX[Wake stalled sessions,<br/>retry model errors once,<br/>redo dead fix rounds]
    RL --> AL[alarm: mail + popup + phone]
```

Other jobs: `report.py` (daily mail), `cost.py` (Claude spend per issue), `seed.py` (labels and issues from a
task board), `pr_lint.py` (PR rules), `router_eval.py` (routing check), `bench/` (model bench).

## Prerequisites

Step-by-step setup: [setup.md](setup.md).

### Both hosts

- **git** and **gh** (GitHub CLI), logged in with push and merge rights on the product repo.
- **Python 3**. Project files (`projects/*.toml`) need **3.11+** (`tomllib`). Tests: `pip install pytest`, then
  `python3 -m pytest -q`.
- **The head model's CLI**, logged in: `claude` by default, or `codex` / `opencode` when `head` says so.
- **At least one builder CLI**, logged in: `claude` (Claude Code), `codex`, `opencode`, `agy` (Antigravity).
  More vendors = cross-vendor review works. With one vendor, the builder's vendor also reviews.
- **Scanners** (optional, warn-only except gitleaks): `gitleaks`, `semgrep`, `osv-scanner`, plus per language
  `swiftlint`, `detekt`, `ruff`, `shellcheck`, `gdlint`. A missing scanner must say so in the review.
- **`factory.local.env`** next to the code (gitignored, `KEY=VALUE`). Env vars win over it.
- **Disk**: over 10 GB free, or the factory stops starting agents.

### Mac (Linear + Cyrus)

- **Linear** workspace and **Cyrus** running (`~/.cyrus/`, `cyrus.log`, `~/.cyrus/.env` with the Linear and mail
  keys). A Linear bot user that builders are delegated to.
- **launchd** jobs: Cyrus, the review pass, a webhook tunnel, a nightly check.
- **Xcode** + simulators for Swift projects. `bin/xcodebuild` wraps it with a lock.
- **Mail.app** with the owner's account (daily report, alarms). `REPORT_EMAIL` in `~/.cyrus/.env`.
- Optional: App Store Connect key (`FACTORY_ASC_*`, `~/.appstoreconnect/private_keys/`) for the status page.

### Linux box (GitHub Issues)

- **systemd user units**: run `systemd/install.sh <project>`, then
  `systemctl --user enable --now grayfactory@<project>.timer grayfactory-supervise@<project>.timer`.
- **`projects/<project>.toml`**: `repo`, `source`, `home`, `backend = "github"`, `host = "linux"`, `key_prefix`,
  `owner_login`, lanes and models, `reviewers`, `gate_command`, acceptance checks. Copy an existing project file.
- **Labels and issues**: `seed.py` from a task board. Add `Depends on: #n` lines before moving issues to `fx:plan`.
- **Local model** for the OpenCode lane: an OpenAI-style server (llama.cpp / LM Studio) and `opencode.json` with
  a `provider` block. Model id in `opencode_model`.
- **Project tools** the checks call, e.g. Godot at `~/tools/godot`, `uv`.
- **`factory.local.env`** keys: `FACTORY_NTFY_TOPIC` (phone push via ntfy.sh), `REPORT_EMAIL`,
  `FACTORY_MAIL_FROM`, `FACTORY_SMTP_PASSWORD` (without it mail stays queued).
- Optional: a local dashboard that shows the `ghstatus.py` snapshot.

### Check it works

```sh
python3 -m pytest -q                                   # full suite
python3 ghstatus.py <project>                          # Linux: snapshot as JSON
tail -f ~/.grayfactory/<project>/review.log          # Linux: pass log
```
