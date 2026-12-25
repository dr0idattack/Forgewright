"""The head model (planner, plan checker, arbiter, supervisor) is a setting, not always Claude."""
import unittest
from unittest import mock

import head

CL = ["--allowedTools", "Read"]


class Command(unittest.TestCase):
    def test_claude_default_is_unchanged(self):
        self.assertEqual(head.command("claude", "P", "opus", CL, claude="/c"), (["/c", "-p", "--model", "opus", "--allowedTools", "Read"], "P"))

    def test_codex_read_only_and_write(self):
        self.assertEqual(head.command("codex:gpt-x", "P", "opus", CL),
                         (["codex", "exec", "-m", "gpt-x", "--sandbox", "read-only", "-"], "P"))
        a, _ = head.command("codex", "P", "opus", CL, write=True)
        self.assertEqual(a, ["codex", "exec", "--dangerously-bypass-approvals-and-sandbox", "-"])

    def test_opencode_takes_the_prompt_as_an_argument(self):
        self.assertEqual(head.command("opencode:go/kimi", "P", "opus", CL, opencode="/oc"),
                         (["/oc", "run", "-m", "go/kimi", "--format", "default", "P"], None))

    def test_antigravity_defaults_to_neon_and_allows_model_override(self):
        self.assertEqual(head.command("antigravity", "P", "opus", CL, agy="/agy"),
                         (["/agy", "--dangerously-skip-permissions", "--model", "gemini-4-neon",
                           "--effort", "medium", "--output-format", "text", "--print-timeout", "15m", "-p", "P"], None))
        self.assertEqual(head.command("antigravity:gemini-helium", "P", "opus", CL, agy="/agy"),
                         (["/agy", "--dangerously-skip-permissions", "--model", "gemini-helium",
                           "--effort", "medium", "--output-format", "text", "--print-timeout", "15m", "-p", "P"], None))

    def test_custom_cmd_head_supports_stdin_and_prompt_placeholder(self):
        self.assertEqual(head.command("cmd:mycli --model xyz", "P", "opus", CL),
                         (["mycli", "--model", "xyz"], "P"))
        self.assertEqual(head.command("cmd:mycli run -p {prompt}", "P", "opus", CL),
                         (["mycli", "run", "-p", "P"], None))
        self.assertEqual(head.command("cmd:mycli --mode {mode}", "P", "opus", CL, write=True),
                         (["mycli", "--mode", "write"], "P"))
        self.assertEqual(head.command("cmd:mycli --mode {mode}", "P", "opus", CL, write=False),
                         (["mycli", "--mode", "read"], "P"))
        # {mode} inside the prompt text must not be rewritten
        self.assertEqual(head.command("cmd:mycli --mode {mode} -p {prompt}", "diff with {mode}", "opus", CL, write=True),
                         (["mycli", "--mode", "write", "-p", "diff with {mode}"], None))
        with self.assertRaises(ValueError):
            head.command("cmd:   ", "P", "opus", CL)

    def test_unknown_head_fails_loud(self):
        with self.assertRaises(ValueError):
            head.command("gemini", "P", "opus", CL)


class Wiring(unittest.TestCase):
    def test_arbiter_and_planner_use_the_head(self):
        import review
        calls = []
        ok = mock.Mock(returncode=0, stdout="1. step", stderr="")
        with mock.patch.object(review, "HEAD", "codex:gpt-x"), \
                mock.patch.object(review, "sh", side_effect=lambda *a, **k: calls.append((a, k)) or ok):
            review.run_arbiter("/t", "ARB")
            review.local_plan("T", "D")
        heads = [(a, k) for a, k in calls if a[0] == "codex"]
        self.assertEqual(len(heads), 2)
        self.assertTrue(all(k["input"] in ("ARB",) or "step plan" in k["input"] for a, k in heads))
        plan_prompt = next(k["input"] for _, k in heads if "step plan" in k["input"])
        self.assertIn("1-to-1", plan_prompt)
        self.assertIn("pr_lint.py", plan_prompt)
        calls.clear()
        with mock.patch.object(review, "HEAD", "codex:gpt-x"), \
                mock.patch.object(review, "BACKEND", "github"), \
                mock.patch.object(review, "sh", side_effect=lambda *a, **k: calls.append((a, k)) or ok):
            review.local_plan("T", "D")
        gh_plan = next(k["input"] for a, k in calls if a[0] == "codex")
        self.assertIn("1-to-1", gh_plan)
        self.assertIn("~/.forgewright/factory/pr_lint.py", gh_plan)
        self.assertLess(gh_plan.index("commit on the current branch"), gh_plan.index("pr_lint.py"))

    def test_supervisor_wakes_the_head_with_full_access(self):
        import supervise_gh
        with mock.patch.object(supervise_gh.subprocess, "run") as run:
            supervise_gh.wake({"head": "codex"}, "FIX IT", "p")
            supervise_gh.wake({}, "FIX IT", "p")
        (a1, k1), (a2, k2) = [(c.args[0], c.kwargs) for c in run.call_args_list]
        self.assertEqual(a1, ["codex", "exec", "--dangerously-bypass-approvals-and-sandbox", "-"])
        self.assertEqual(a2[1:], ["-p", "--model", "opus", "--permission-mode", "bypassPermissions"])
        self.assertEqual((k1["input"], k2["input"]), ("FIX IT", "FIX IT"))


if __name__ == "__main__":
    unittest.main()
