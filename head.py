"""The head model: planner, plan checker, arbiter and supervisor (docs/how-it-works.md).

`head` setting: "claude" (default), "codex[:model]", "opencode:<model>", "antigravity[:model]",
or "cmd:<command>" (split with shlex; supports optional {prompt} and {mode} placeholders, passing
the prompt on stdin when {prompt} is omitted).
OpenCode has no read-only switch; the head's read-only jobs run in throwaway worktrees.
"""
import shlex


def command(spec, prompt, claude_model, claude_flags, write=False, claude="claude", opencode="opencode", agy="agy"):
    """(argv, stdin) for one head call. claude_flags keep each Claude call exactly as it was."""
    kind, _, model = (spec or "claude").partition(":")
    if kind == "claude":
        return [claude, "-p", "--model", model or claude_model, *claude_flags], prompt
    if kind == "codex":
        mode = ["--dangerously-bypass-approvals-and-sandbox"] if write else ["--sandbox", "read-only"]
        return ["codex", "exec", *(["-m", model] if model else []), *mode, "-"], prompt
    if kind == "opencode" and model:
        return [opencode, "run", "-m", model, "--format", "default", prompt], None
    if kind == "antigravity":
        return [agy, "--dangerously-skip-permissions", "--model", model or "gemini-4-neon",
                "--effort", "medium", "--output-format", "text", "--print-timeout", "15m", "-p", prompt], None
    if kind == "cmd":
        tokens = shlex.split(model)
        if not tokens:
            raise ValueError(f"unknown head {spec!r}: empty cmd template")
        mode = "write" if write else "read"
        uses_prompt = any("{prompt}" in t for t in tokens)
        argv = [t.replace("{mode}", mode).replace("{prompt}", prompt) for t in tokens]
        return argv, (None if uses_prompt else prompt)
    raise ValueError(f"unknown head {spec!r}: use claude, codex[:model], opencode:<model>, antigravity[:model] or cmd:<command>")
