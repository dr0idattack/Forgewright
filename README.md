<p align="center"><img src="docs/img/forgewright-banner.svg" alt="Forgewright: a software factory. Issues go in, merged PRs come out." width="100%"></p>

Forgewright is a software factory that runs without a person: issues go in, merged PRs come out.

**Build your own:** read [docs/Forgewright-blueprint.pdf](docs/Forgewright-blueprint.pdf). It has the same text as
[docs/how-it-works.md](docs/how-it-works.md) (how it works) and [docs/setup.md](docs/setup.md) (how to set it up).

## What it does

- **Intake.** It gets issues from GitHub Issues or from Linear. On GitHub, `fx:*` labels show the state of each issue.
- **Plan.** On GitHub, the head model writes a step plan for the local model. A second call checks the plan.
- **Route.** It sends each issue to a builder. It uses the kind of work, the difficulty and the quota that is left.
- **Review.** Free scanners run first. Only gitleaks can stop a PR. Then a reviewer from a different vendor
  examines the PR. If the review fails, the builder does a fix round.
- **Arbiter.** If the fix rounds do not make progress, the head model decides. It merges and files follow-up
  issues, or it sends the PR back.
- **Merge.** It merges a PR when the review passes and main is green. Issues with `gate:owner` wait for the owner.
- **Repair main.** A gate runs on each new main. If main is red, it files an urgent issue. When main is green
  again, it closes that issue.
- **Nothing stays stuck.** Every 15 minutes, a supervisor looks for stuck cards. It starts the head model to
  repair a card, or it sends a push message to the owner's phone.
- **Learning.** A daily retro turns repeated review failures into lessons for the planner, the builders and
  the reviewer. The dashboard shows the weekly review fail rate.
- **Dashboard.** `github/ghdash.py` shows a local web page with an inbox (approve, reject or answer from it;
  answers also release human holds and apply explicit builder/model hints) for the GitHub backend. For the
  Linear backend, `mac/status.py` shows a token-protected **Needs you** inbox and 7-day reviewer/builder health
  (`Health 7d`).
- **Head model.** Model-agnostic and configurable via `head` in `projects/<project>.toml` (or `FACTORY_HEAD`):
  `claude`, `antigravity[:model]` (default `gemini-4-neon`), `codex[:model]`, `opencode:<model>`, or
  `cmd:<command>` (falls back to `claude` if `head` is omitted; see `head.py`).

`review.py` runs one pass every 2 minutes. [DECISIONS.md](DECISIONS.md) tells why the factory works as it does.

To run the tests: `python3 -m pytest -q`.

## Layout

| Path | What it is |
|---|---|
| `~/dev/forgewright` | This repo. |
| `~/.forgewright/factory` | Typical live copy for GitHub-backend installs (Linux, macOS, or other hosts). Each project uses `~/.forgewright/<project>`. |
| `~/.cyrus/factory` | Typical live copy for Linear + Cyrus installs. |
| `routing.py`, `lanes.py`, `prompts.py`, `leases.py`, `gate_logic.py` | Pure shared modules used by both Linear and GitHub backends (routing and tiers, lane registry and multi-slot state, prompts and capabilities, atomic leases, gate logic). |
| `projects/<project>.toml` | The settings for one project (`projectcfg.py`), including independent `backend` (`github` or `linear`) and `host` (`linux`, `mac`, etc.) choices. An env var overrides a setting. |
| `mac/` | macOS host helpers and Linear-backend tools: supervisor, status page, App Store Connect, iPhone install, Claude cost, `xcodebuild`/`swift`/`xcrun` locks. |
| `linux/` | Linux host helper: `adb` wrapper that refuses physical devices. |
| `github/` | GitHub-backend scripts (host-agnostic): supervisor, status data, dashboard. |
| `skills/supervisor/` | A skill for an agent that supervises any install. To install it for Claude Code: `mkdir -p ~/.claude/skills && ln -s <live copy>/skills/supervisor ~/.claude/skills/supervisor`. Put your own rules in `<live copy>/supervisor.local.md` (Git ignores it). |
| `tests/` | The tests (`python3 -m pytest -q` runs them all). |
| `systemd/` | Linux `systemd` timers for the pass and supervisor, plus the dashboard service (other hosts use their own scheduler, such as `launchd` on macOS). |

After each merge, run `git -C <live copy> pull`.

## Archive

Old plans, kept for their history:

- [docs/archive/backends-plan.md](docs/archive/backends-plan.md): how we added the GitHub backend next to Linear (complete).
- [docs/archive/introspection-plan.md](docs/archive/introspection-plan.md): rework and cost tracking (partly complete).

## License

MIT, see [LICENSE](LICENSE).
