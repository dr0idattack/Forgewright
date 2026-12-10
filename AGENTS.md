# grayfactory — agent rules (keep this file under 1,500 characters)

One codebase, two hosts: the Mac (Linear + Cyrus) and linuxbox (GitHub Issues, systemd). Why things are as they
are: `DECISIONS.md`; how it works: `docs/how-it-works.md`. Read only the part you touch.

- Ship through a PR with a failing test first. Merge your own PR when the tests pass, then `git pull` the live copy
  (`~/.cyrus/factory` on the Mac, `~/.grayfactory/factory` on linuxbox).
- Do not change Mac/Linear defaults; host differences hang on `HOST`, `BACKEND` or `projects/<project>.toml`.
- Nothing sits stuck: fix it in code, or push the owner's phone (`phone_push.py`). After a manual step, check the
  card can run again.
- A check that cannot run must say so; never skip in silence.
- Fix factory faults here, not with cards in a product repo.
- Never read or print credentials. Never edit a product repo's AGENTS.md or PRD without the owner.
- Be token-lean: prompts, lessons files and this file stay short. Add a `DECISIONS.md` entry, not a paragraph here.
