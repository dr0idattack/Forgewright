<p align="center"><img src="docs/img/forgewright-banner.svg" alt="Forgewright: AI software factory, issues in, merged PRs out" width="100%"></p>

AI software factory supervisor: issues in, merged PRs out.

The code, paths and units still use its first name, `grayfactory` (for example `~/.grayfactory/`).

**Blueprint** to build your own: [docs/Forgewright-blueprint.pdf](docs/Forgewright-blueprint.pdf)
(how it works + step-by-step setup), or read [docs/how-it-works.md](docs/how-it-works.md), then
[docs/setup.md](docs/setup.md).

- **Intake:** issues from Linear (Cyrus starts the builder sessions) or from GitHub Issues (`fx:*` labels; the
  factory starts the builders itself, one job per lane).
- **Planning (GitHub projects):** the head model writes a step plan for the local model; a second head call checks it.
- **Routing:** each issue goes to a builder by kind (art, sound, writing, design, code), difficulty and which
  subscription has quota left (Claude, Codex, OpenCode / local model, Antigravity).
- **Review:** free scanners first (gitleaks blocks), then an adversarial reviewer from a different vendor than the
  builder, with no access to the builder's reasoning. A failed review gets a fix round.
- **Arbiter:** when fix rounds stall, a read-only head model decides: merge with follow-up issues, or send back.
- **Merge:** review-passed PRs merge once main is green. `gate:owner` issues wait for the owner.
- **Self-healing main:** a gate runs on every new main. Red files an urgent issue for a builder, a suspected flake
  gets one rerun, and green closes the red issue.
- **Nothing sits stuck:** stalled sessions are woken, model errors are retried once, dead fix rounds are redone. A
  supervisor every 15 min wakes a fresh head session for a stuck card, or pushes the owner's phone (ntfy).
- **Head model:** Claude by default; `head = "codex[:model]"` or `"opencode:<model>"` in the project file (`head.py`).

`review.py` runs one pass every 2 minutes (launchd on the Mac, `systemd --user` on Linux). How it works, with
diagrams and prerequisites: [docs/how-it-works.md](docs/how-it-works.md) (also as PNGs in `docs/img/`). Why the
models, tiers and timings are what they are: [DECISIONS.md](DECISIONS.md). Tests: `python3 -m pytest -q`.

## Layout

| Path | Role |
|---|---|
| `~/dev/grayfactory` | This repo. Edit and commit here. |
| `~/.cyrus/factory` | Live copy on the Mac (Linear projects). Logs and `state.json` live there, not in git. |
| `~/.grayfactory/factory` | Live copy on Linux (GitHub projects). Each project's home is `~/.grayfactory/<project>`. |
| `projects/<project>.toml` | Per-project settings (`projectcfg.py`): `backend`, `host`, `head`, lanes, reviewers, gate. Env vars win. |
| `systemd/` | Linux timers for the pass and the supervisor: `systemd/install.sh <project>`. |

After a merge: `git -C <live copy> pull`.

## Docs

- [docs/how-it-works.md](docs/how-it-works.md): diagrams, orchestration, prerequisites.
- [docs/setup.md](docs/setup.md): step-by-step setup of your own copy.
- [docs/Forgewright-blueprint.pdf](docs/Forgewright-blueprint.pdf): both docs as one PDF (the blueprint).
- [docs/backends-plan.md](docs/backends-plan.md): how the GitHub backend was added next to Linear (done).
- [docs/introspection-plan.md](docs/introspection-plan.md): rework and cost tracking (partly built).

## License

MIT, see [LICENSE](LICENSE).
