"""The head model: planner, plan checker, arbiter and supervisor (docs/how-it-works.md).

`head` setting: "claude" (default), "codex[:model]" or "opencode:<model>".
OpenCode has no read-only switch; the head's read-only jobs run in throwaway worktrees.
"""


def command(spec, prompt, claude_model, claude_flags, write=False, claude="claude", opencode="opencode"):
    """(argv, stdin) for one head call. claude_flags keep each Claude call exactly as it was."""
    kind, _, model = (spec or "claude").partition(":")
    if kind == "claude":
        return [claude, "-p", "--model", model or claude_model, *claude_flags], prompt
    if kind == "codex":
        mode = ["--dangerously-bypass-approvals-and-sandbox"] if write else ["--sandbox", "read-only"]
        return ["codex", "exec", *(["-m", model] if model else []), *mode, "-"], prompt
    if kind == "opencode" and model:
        return [opencode, "run", "-m", model, "--format", "default", prompt], None
    raise ValueError(f"unknown head {spec!r}: use claude, codex[:model] or opencode:<model>")
