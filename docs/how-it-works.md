# How Forgewright works

This document tells how the factory works. [setup.md](setup.md) tells how to set it up.
[Forgewright-blueprint.pdf](Forgewright-blueprint.pdf) has the two documents in one file.
[loops.html](loops.html) shows the factory as nested loops, from the owner loop down to the fix rounds inside each pass.

Issues go in. Merged PRs come out. One codebase runs on two hosts:

| | **Mac** (Linear backend) | **Linux computer** (GitHub backend) |
|---|---|---|
| Tracker | Linear issues | GitHub Issues. The `fx:*` labels show the state. |
| Starts the builders | Cyrus, when an issue mentions `@factory` | The factory. Each "lane" runs one job at a time. |
| Timer | launchd, every 2 minutes | `systemd --user`, every 2 minutes |
| Live copy | `~/.cyrus/factory` | `~/.forgewright/factory` |
| Status page | `mac/status.py` (a local web page) | `github/ghdash.py` (a local web page, port 3458) |

Two settings in `projects/<project>.toml` set the mode. `FACTORY_PROJECT` selects the file.

- `backend`: `linear` (the default) or `github`. This sets the tracker and what starts the builders.
- `host`: `mac` (the default) or `linux`. This sets only the host jobs: watchdog, Xcode cleanup and mail.

The two settings are independent. Now we use Mac with Linear, and Linux with GitHub.

## Orchestration

No process runs all the time. A timer starts `review.py` every 2 minutes. One pass does one step for each card.
Then it saves `state.json` and stops.

- **State.** The factory keeps state in three places: the tracker (Linear states or `fx:*` labels), the PR commit
  status (`factory/review`) and `<home>/state*.json` (jobs, fix-round counts and alarms).
- **Builders run in the background.** On Linear, Cyrus runs them. On GitHub, the lanes run them, one job for each
  lane. The factory writes their process IDs in `state.json`. The next pass finds the result (a PR, a fix push or
  no commit) and moves the card.
- **One pass at a time.** A lock file in `home` stops a second pass for the same project.
- **Reviews run in the background.** A pass starts one review job per lane (`review.py --review-job`) and does
  not wait for it. The job never writes `state.json`: it writes its state changes to `review-job*.json.done`, and
  the next pass merges them. A job past `REVIEW_JOB_LIMIT` (4 h) is stopped and its PR is reviewed again; after
  2 stops on one head the owner decides. `FACTORY_INLINE_REVIEW=1` (env or `factory.local.env`) reviews inside the pass.
- **One process for each project.** Each project has its own timer. Set `secondary = true` in all instances
  but one. This stops the shared jobs (cleanup, mail and archive) in those instances.
- **A supervisor timer** runs every 15 minutes. It examines the passes from the outside (see section 3).
- **The head model** writes plans, checks plans, decides stalled reviews and supervises. The default is Claude.
  To use a different model, set `head` to `codex[:model]` or `opencode:<model>` (see `head.py`).

## Routing

A model labels each issue. Fixed rules in the code select the builder. Thus a wrong label sends only one issue
to the wrong builder, and the rules are easy to test.

**Step 1: Label the issue (a model).** The label has a kind (art, sound, writing, design or code) and a difficulty
(easy, medium or hard). `classify_issue` uses the first answer from this list:

1. The `/decide` endpoint of the local model. The factory uses the answer only if the model is 80% sure or more
   of the kind (`DECIDE_SURE`).
2. Haiku, through the `claude` CLI.
3. The local model in chat mode.
4. Keywords. This step uses no model, so the label step always gives an answer.

The factory keeps each label. It labels the issue again only when the title or the description changes.

**Step 2: Select the builder (fixed rules).** `route_agent` uses these rules:

- A tag in the issue (`agent=`, `builder=` or `model=`) overrides the rules.
- Design goes to Claude.
- Sound goes to Antigravity.
- Writing that is not hard goes to OpenCode.
- All other work goes to Codex.

**Step 3: Balance the load (fixed rules).** `balance` moves general work to the builder with the fewest open
issues. It does not use a builder that is down or has no quota (a short test call finds this). Art never goes to
OpenCode. The difficulty then selects the model tier (`TIERS`).

`router_eval.py` measures the accuracy of each label step on a fixed set of issues.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#eef3f8','primaryBorderColor':'#4a7bb0','primaryTextColor':'#16202b','lineColor':'#5b7ea6','edgeLabelBackground':'#e3ecf5','tertiaryColor':'#f6f9fc'}}}%%
flowchart LR
    I[New issue] --> T{Tag?}
    T -- yes --> TB[The builder<br/>from the tag]
    T -- no --> L[Label: kind and difficulty<br/>decide, Haiku, local chat<br/>or keywords]
    L --> K{Kind?}
    K -- design --> C[Claude]
    K -- sound --> A[Antigravity]
    K -- writing, not hard --> O[OpenCode]
    K -- all other --> BAL[balance: the least<br/>busy builder that is<br/>up and has quota]
    TB --> TR[Difficulty selects<br/>the model tier]
    C --> TR
    A --> TR
    O --> TR
    BAL --> TR
```

## Dashboard (GitHub backend)

`github/ghdash.py` shows one local web page at `http://127.0.0.1:3458`. It shows all GitHub-backend projects. The page
refreshes every 20 seconds, but not while you write in a text box.

![The dashboard](img/dashboard.png)

The page has these parts:

- **Inbox.** All items that wait for you: PRs with `needs-owner`, and issues in `fx:needs-owner` or `fx:blocked`.
  Each item shows the reason from the factory, and the images or sounds to examine.
- **Lanes.** The job in each lane, its model, its time and the end of its log.
- **Stages.** The number of issues in each `fx:*` stage, and the active issues.
- **Open PRs** and **Recently closed**, with the review result.
- **Models.** Which model does which job, and which builders are down.
- **Learning.** The review fail rate for this week and last week, and the lessons file.
- **Log.** The end of `review.log`.

The inbox buttons change GitHub:

| Button | What it does |
|---|---|
| Approve | Writes `approved` on the issue. The factory merges the PR on the next pass. |
| Reject the PR | Closes the PR. The issue goes back to `fx:plan` with your reason. |
| Send the answer | Adds your answer to the issue body. The issue goes back to `fx:plan`. |
| Send change notes | On an owner gate: files a new issue with your notes. The gate comes back after that merge. |

`github/ghstatus.py` collects the data. It reads the state file, the log, the systemd timer and GitHub (60 s cache).
`ghdash.py` only shows the data and sends the button actions.

Security: the server listens on `127.0.0.1` only. It accepts only the host names `127.0.0.1` and `localhost`.
Each button sends a secret token that the server makes when it starts. Thus a different web page cannot use
the buttons.

## Learning from failed reviews (GitHub backend)

Set `lessons_file` in the project file (for example `docs/lessons.md`). Then the factory learns from its
failed reviews:

1. **Record.** Each review verdict (pass or fail) goes into the state file. The factory keeps 4 weeks.
2. **Retro.** One time each day, `github/supervise_gh.py` starts the head model. It reads the failed reviews,
   the plan-review notes and the cards that moved to a stronger builder. It also gets the review fail rate for
   this week and last week.
3. **Lessons.** A cause that comes back on 2 or more cards, or costs 3 or more review rounds, becomes a lesson.
   The retro writes it in the lessons file, in one of 4 sections: for card writers, planners, builders or
   reviewers. It removes lessons that did not come back in 30 days.
4. **Use.** Each role gets only its own sections:

   | Role | Gets the sections |
   |---|---|
   | Planner and plan checker | For planners, For builders |
   | Builder | For builders |
   | Reviewer | For reviewers |

5. **Code.** When a lesson is better as a check in code, the retro patches the factory (test first) or files
   a card for the product.
6. **Measure.** If the fail rate did not go down, the retro makes the lessons sharper. The dashboard shows the
   same fail rate.
7. **Score each version (A/B test).** Each verdict also keeps the version of the lessons file (its git hash).
   An issue counts under the version that was live at its first review. For each version the factory shows:
   issues, the share that passed the first review, and the average review rounds until the pass. When the
   newest and the version before each have 5 finished issues, it compares them. If the newest is worse, the
   retro must revert that lessons change. Tests in `tests/test_learning.py` (ScoreMath) check the math against
   a hand-worked case and a second, plain implementation on random data.
8. **Fixed and broken kinds.** Each failed review also keeps its fail kinds: tests, ui, sound, security, docs,
   build, pre-check or other. Fixed words in the blocker and major findings give the kind, so no model runs.
   For each kind, the factory compares its share of reviews under the newest lessons version with the version
   before. A rise of 10 points or more (with at least 3 fails) is "broken"; a drop like that is "fixed". The
   retro removes or narrows the lesson behind each broken kind, and keeps the lessons behind fixed kinds.
   This is the reflection step of AutoSaddler (Microsoft research), without the cost of replays.
9. **Cost.** Each builder and reviewer run keeps its agent time, and its tokens when the tool prints them
   (Codex prints "tokens used"; JSON logs give `input_tokens` and `output_tokens`). Each lessons version shows
   agent minutes and tokens per finished issue. More passes for 25% more agent time is "costly", not
   "better"; the same passes for 20% less time is "better". This idea is from HarnessMM (success and cost
   together).
10. **Holdout (true A/B test).** Step 7 compares versions one after the other, so a new model or a different
   card mix in the same days also changes the score. Set `lessons_holdout = 0.2` in the project file to
   measure the lessons themselves. Then 20% of issues get no planner or builder lessons. A hash of the issue key
   picks the arm, so an issue stays in its arm on every run. Reviewers keep their lessons in both arms, so both
   arms are judged the same way. Each review records the arm. The retro and the status page compare the arms
   over the same days, models and queue. An issue that has not passed yet counts too. The factory gives the
   difference in first-review pass rate, with a 95% range. When the range is above 0, the lessons help. When
   it is below 0, they hurt, and the retro must cut or rewrite them. Each arm needs 30 reviewed issues first.
   Holdout reviews never score a lessons version (step 7) or a fail kind (step 8). The default is 0 (off).

## 1. One pass (`review.py main()`)



```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#eef3f8','primaryBorderColor':'#4a7bb0','primaryTextColor':'#16202b','lineColor':'#5b7ea6','edgeLabelBackground':'#e3ecf5','tertiaryColor':'#f6f9fc'}}}%%
flowchart TD
    T[Timer: launchd or systemd, every 2 min] --> L{Is the lock free?}
    L -- no --> X[Stop]
    L -- yes --> C[Clean up worktrees and held mail]
    C --> I[Read the open PRs and issues]
    I --> B{Which backend?}
    B -- linear --> D[dispatch: send each issue to a builder.<br/>Cyrus starts the session.]
    B -- github --> P[promote_backlog, then plan_github.<br/>The head model writes a plan. A second call checks it.]
    D --> S[Side lanes: run_side]
    P --> S
    S --> O[Read the owner comments]
    O --> G[Run the main gate on a new main]
    G --> R[Collect the ended review job.<br/>Start one job for a new PR head.]
    R --> M[Merge the PRs that passed review]
    M --> H[Heal and look for stalls]
    H --> W[Write state.json. End the pass.]
```

## 2. The life of one issue

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#eef3f8','primaryBorderColor':'#4a7bb0','primaryTextColor':'#16202b','lineColor':'#5b7ea6','edgeLabelBackground':'#e3ecf5','tertiaryColor':'#f6f9fc'}}}%%
flowchart TD
    A[Issue in<br/>Linear or GitHub] --> PL[Plan<br/>GitHub: the head model writes a plan.<br/>A second call approves or changes it.]
    PL --> RT[Route<br/>by kind, difficulty and quota]
    RT --> BU[Build<br/>Claude, Codex, OpenCode local<br/>or Antigravity]
    BU --> PR[The builder opens a PR]
    PR --> SC[Free scanners<br/>gitleaks can stop the PR.<br/>The others only add notes.]
    SC --> RV[Review<br/>by a different vendor than the builder]
    RV -- pass --> MG[Merge when main is green]
    RV -- fail --> FX[Fix round<br/>by the same builder]
    FX --> RV
    FX -- no progress --> AR[Arbiter: the head model, read-only.<br/>Merge and file follow-ups, or send back.]
    AR --> MG
    AR --> FX
    MG --> GT[Main gate on the new main]
    GT -- red --> RED[Urgent issue for a builder:<br/>main is red]
    GT -- green --> OK[Done. Close the red-main issue.]
    PR -. local build fails .-> RP[Make a smaller plan.<br/>Then send to a stronger model.]
    RP --> BU
```

GitHub label states: `fx:backlog` → `fx:plan` → `fx:plan-review` → `fx:ready` → `fx:building` → `fx:review` →
`fx:merged`. Other states: `fx:needs-owner`, `fx:blocked` and `fx:paused`. The factory never merges an issue
with `gate:owner` by itself.

## 3. Nothing stays stuck

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#eef3f8','primaryBorderColor':'#4a7bb0','primaryTextColor':'#16202b','lineColor':'#5b7ea6','edgeLabelBackground':'#e3ecf5','tertiaryColor':'#f6f9fc'}}}%%
flowchart TD
    ST[Supervisor timer<br/>every 15 min] --> CK[mac/supervise.py or github/supervise_gh.py<br/>Script checks. No model tokens.]
    CK -- all cards move --> Q[Do nothing]
    CK -- a card is stuck --> CL[Start a new head-model<br/>session to repair it]
    CK -- the owner must act --> PH[phone_push.py<br/>sends an ntfy push to the owner]
    RL[review.py heal] --> FIX[Restart stalled sessions.<br/>Retry a model error one time.<br/>Restart dead fix rounds.]
    RL --> AL[Alarm: mail, popup and phone push]
```

Other jobs:

- `report.py` sends a daily mail.
- `mac/cost.py` shows the Claude cost for each Linear issue.
- `seed.py` makes labels and issues from a task board.
- `pr_lint.py` checks the PR rules.
- `stop_lint.py` is a Claude Code Stop hook: a Claude builder with a ready PR cannot finish while `pr_lint.py` has
  findings (3 times at most). Add it once, under `hooks.Stop` in `~/.claude/settings.json`:
  `{"hooks": [{"type": "command", "command": "python3 ~/.cyrus/factory/stop_lint.py", "timeout": 120}]}`.
- `router_eval.py` checks the routing.
- `bench/` compares models.

## Prerequisites and setup

See [setup.md](setup.md).
