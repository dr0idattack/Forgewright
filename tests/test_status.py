import unittest
import json
import time
from status import card_line, agents, descendants, opencode_steps, model_states, pr_line, active_trees, FACTORY

PS = """  PID     ELAPSED COMMAND
  101    05:10 /x/claude-agent-sdk-darwin-arm64/claude --output-format stream-json
  102 01:02:03 agy --dangerously-skip-permissions --model gemini-3.8-flash-medium -p You work
  103    00:30 codex exec --json do it
  104    00:40 opencode run --model x hello
  105    00:50 /opt/homebrew/bin/python3 something
  106    00:55 opencode serve --service
"""

class AgentTests(unittest.TestCase):
    def test_finds_each_agent_kind_with_its_issue(self):
        cwds = {"101": "/h/.cyrus/worktrees/PLA-41", "102": "/h/.cyrus/agy-worktrees/PLA-42",
                "103": "/h/.cyrus/worktrees/PLA-9", "104": "/tmp/x"}
        rows = agents(PS, cwds.get)
        self.assertEqual([(r["agent"], r["issue"], r["elapsed"]) for r in rows],
                         [("claude", "PLA-41", "05:10"), ("antigravity", "PLA-42", "01:02:03"),
                          ("codex", "PLA-9", "00:30"), ("opencode", "", "00:40")])

    def test_codex_app_server_counts_once_and_owner_session_is_skipped(self):
        ps = """  PID    ELAPSED COMMAND
 49325    05:07 /Users/u/.nvm/versions/node/v22.17.1/bin/node /Users/u/.nvm/versions/node/v22.17.1/lib/node_modules/cyrus-ai/node_modules/@openai/codex/bin/codex.js app-server --listen stdio://
 49326    05:07 /Users/u/.nvm/versions/node/v22.17.1/lib/node_modules/cyrus-ai/node_modules/@openai/codex-darwin-arm64/vendor/aarch64-apple-darwin/bin/codex app-server --listen stdio://
 49392    05:06 /Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node --import file:///x.mjs
  2178 01-19:32:32 claude --model claude-opus-4-6 --dangerously-skip-permissions
"""
        cwds = {"49325": "/Users/u/.cyrus/worktrees/PLA-35", "49326": "/Users/u/.cyrus/worktrees/PLA-35",
                "49392": "/Applications", "2178": "/Users/u/dev/appone"}
        rows = agents(ps, cwds.get)
        self.assertEqual([(r["pid"], r["agent"], r["issue"]) for r in rows], [("49326", "codex", "PLA-35")])

    def test_codex_desktop_daemon_is_not_an_agent(self):
        ps = """  PID    ELAPSED COMMAND
 43480 04:43:20 /Users/u/.codex/packages/app-server-daemon/releases/0.169.1-aarch64-apple-darwin/bin/codex app-server daemon pid-update-loop
 69005    32:44 /Users/u/.codex/packages/app-server-daemon/releases/0.169.1-aarch64-apple-darwin/bin/codex app-server --listen unix:// --analytics-default-enabled --managed-daemon
"""
        rows = agents(ps, {"43480": "/Users/u", "69005": "/Users/u"}.get)
        self.assertEqual(rows, [])

    def test_issue_comes_from_a_child_process_in_the_worktree(self):
        ps = """  PID    ELAPSED COMMAND
 49326    05:07 /Users/u/.nvm/versions/node/v22.17.1/lib/node_modules/cyrus-ai/node_modules/@openai/codex-darwin-arm64/vendor/aarch64-apple-darwin/bin/codex app-server --listen stdio://
"""
        tree = """  PID  PPID COMMAND
 49326 49325 codex app-server
 50001 49326 /bin/zsh -c xcodebuild test
 50002 50001 xcodebuild test
"""
        cwds = {"49326": "/Users/u", "50001": "/Users/u/.cyrus/worktrees/PLA-35", "50002": "/Users/u/.cyrus/worktrees/PLA-35"}
        rows = agents(ps, cwds.get, tree)
        self.assertEqual([(r["agent"], r["issue"]) for r in rows], [("codex", "PLA-35")])

class ReviewTests(unittest.TestCase):
    def test_claude_cli_in_a_review_worktree_is_a_review_row(self):
        ps = """  PID    ELAPSED COMMAND
 3001    00:20 claude -p --output-format text --model claude-x
"""
        cwds = {"3001": "/Users/u/.cyrus/factory/review-worktrees/PLA-63-ab12"}
        rows = agents(ps, cwds.get)
        self.assertEqual([(r["agent"], r["role"], r["issue"]) for r in rows], [("claude", "review", "PLA-63")])

    def test_owner_claude_session_is_not_an_agent(self):
        ps = """  PID    ELAPSED COMMAND
 2178 01-19:32:32 claude --model claude-opus-4-6 --dangerously-skip-permissions
"""
        cwds = {"2178": "/Users/u/dev/appone"}
        self.assertEqual(agents(ps, cwds.get), [])

    def test_builder_rows_have_role_build(self):
        ps = """  PID    ELAPSED COMMAND
 103    00:30 codex exec --json do it
"""
        rows = agents(ps, {"103": "/h/.cyrus/worktrees/PLA-9"}.get)
        self.assertEqual([(r["agent"], r["role"]) for r in rows], [("codex", "build")])

    def test_codex_in_a_review_worktree_has_role_review(self):
        ps = """  PID    ELAPSED COMMAND
 4001    00:05 codex exec --sandbox read-only -m gpt -
"""
        cwds = {"4001": "/Users/u/.cyrus/factory/review-worktrees/PLA-63-cd34"}
        rows = agents(ps, cwds.get)
        self.assertEqual([(r["agent"], r["role"], r["issue"]) for r in rows], [("codex", "review", "PLA-63")])

class OpencodeTests(unittest.TestCase):
    def test_factory_probe_and_plan_runs_are_rows_with_model(self):
        ps = f"""  PID    ELAPSED COMMAND
 5001    00:02 opencode run --format json --model linuxbox/linuxbox-qwen-27b-ud Reply with: ok
 5002    00:09 opencode run -m linuxbox/plan-model --format json Write the plan for PLA-70
"""
        cwds = {"5001": str(FACTORY), "5002": str(FACTORY)}
        rows = agents(ps, cwds.get)
        self.assertEqual([(r["agent"], r["role"], r["issue"], r["model"]) for r in rows],
                         [("opencode", "probe", "-", "linuxbox/linuxbox-qwen-27b-ud"),
                          ("opencode", "plan", "-", "linuxbox/plan-model")])

    def test_opencode_builder_row_shows_model(self):
        ps = """  PID    ELAPSED COMMAND
 5003    00:04 opencode run -m linuxbox/exec-model --format default do it
"""
        rows = agents(ps, {"5003": "/Users/u/.cyrus/worktrees/PLA-5"}.get)
        self.assertEqual([(r["agent"], r["issue"], r["model"]) for r in rows],
                         [("opencode", "PLA-5", "linuxbox/exec-model")])

    def test_owner_opencode_tui_stays_hidden(self):
        ps = """  PID    ELAPSED COMMAND
 5004    09:00 opencode --model linuxbox/x
 5005    09:00 /Applications/OpenCode.app/Contents/MacOS/OpenCode
"""
        self.assertEqual(agents(ps, {"5004": str(FACTORY), "5005": str(FACTORY)}.get), [])


class PrLineTests(unittest.TestCase):
    def test_pr_line_shows_labels_mergeable_and_review_status(self):
        pr = {"number": 66, "title": "big creature", "labels": [{"name": "build"}, {"name": "ui"}], "mergeable": "MERGEABLE"}
        self.assertEqual(pr_line(pr, "success claude: pass"),
                         "#66 big creature  [build,ui] MERGEABLE \u00b7 review: success claude: pass")

    def test_pr_line_without_factory_status_says_none(self):
        pr = {"number": 7, "title": "t", "labels": [], "mergeable": "UNKNOWN"}
        self.assertEqual(pr_line(pr, ""), "#7 t  [] UNKNOWN \u00b7 review: none")

    def test_pr_line_marks_a_draft(self):
        pr = {"number": 67, "title": "t", "labels": [], "mergeable": "MERGEABLE", "isDraft": True}
        self.assertEqual(pr_line(pr, ""), "#67 t  [] MERGEABLE \u00b7 draft \u00b7 review: none")


class DetailTests(unittest.TestCase):
    def test_descendants_walks_the_process_tree(self):
        ps = """  PID  PPID COMMAND
  10     1 opencode run
  11    10 /bin/zsh -c swift build
  12    11 swift-build -c release
  13     1 other
"""
        self.assertEqual([c for _, c in descendants(ps, "10")], ["/bin/zsh -c swift build", "swift-build -c release"])

    def test_opencode_steps_show_reasoning_tools_and_text(self):
        msg = {"content": [
            {"type": "reasoning", "text": "Think about the build."},
            {"type": "tool", "name": "shell", "state": {"status": "completed", "input": {"command": "swift build"},
                                                       "content": [{"type": "text", "text": "Build complete!"}]}},
            {"type": "reasoning", "text": ""},
            {"type": "text", "text": "Done."}]}
        steps = opencode_steps([json.dumps(msg)])
        self.assertEqual(steps, ["think: Think about the build.",
                                 "shell [completed]: swift build\n  -> Build complete!",
                                 "say: Done."])

    def test_opencode_steps_skip_bad_rows(self):
        self.assertEqual(opencode_steps(["not json"]), [])


if __name__ == "__main__":
    unittest.main()


class ModelStatesTest(unittest.TestCase):
    def test_each_model_is_ok_down_until_or_unprobed(self):
        st = {"model_down": {"a/x": 1794493200 + 3600, "a/old": 100}, "model_probed": {"a/x": 1, "a/old": 1, "a/y": 1}}
        rows = dict(model_states(st, 1794493200, ["a/x", "a/old", "a/y", "a/never"]))
        self.assertTrue(rows["a/x"].startswith("down until "))
        self.assertEqual(rows["a/old"], "ok")
        self.assertEqual(rows["a/y"], "ok")
        self.assertEqual(rows["a/never"], "not checked")


class AgyQueueTest(unittest.TestCase):
    def test_out_of_quota_shows_local_reset_time(self):
        from status import agy_queue
        down = 1794493200 + 3600
        st = {"agy_down_until": down, "agy": None}
        self.assertEqual(agy_queue(st, 1794493200),
                         "Antigravity: out of quota until " + time.strftime("%Y-%m-%d %H:%M", time.localtime(down)))

    def test_no_outage_shows_idle_or_running_job(self):
        from status import agy_queue
        self.assertEqual(agy_queue({"agy_down_until": 100, "agy": None}, 1000), "Antigravity: idle")
        self.assertEqual(agy_queue({"agy": {"key": "PLA-9"}}, 1000), "Antigravity: PLA-9")


class AgyProbeRowTest(unittest.TestCase):
    def test_agy_reply_ok_probe_is_a_probe_row(self):
        ps = """  PID    ELAPSED COMMAND
 5010    00:03 agy --dangerously-skip-permissions --model gemini-4 --output-format text --print-timeout 2m -p Reply with: ok
"""
        rows = agents(ps, {"5010": "/Users/u/.cyrus/repos/appone"}.get)
        self.assertEqual([(r["agent"], r["role"], r["issue"]) for r in rows], [("antigravity", "probe", "-")])


class ActiveTreeTests(unittest.TestCase):
    # Codex runs every session in one app-server process from ~, so worktree activity is the signal.
    def test_lists_worktrees_changed_recently_that_have_no_agent_row(self):
        now = 10_000
        seen = {"PLA-1": now - 60, "PLA-2": now - 3_000, "PLA-3": now - 30}
        self.assertEqual(active_trees(seen, now, shown={"PLA-3"}), [("PLA-1", 1)])



class TestRunTests(unittest.TestCase):
    def test_bench_grid_keeps_latest_result_per_model_and_task(self):
        from status import bench_grid
        rows = [
            {"time": "11:40", "model": "linuxbox-model", "task": "lru", "secs": 400, "score": "4/5"},
            {"time": "11:50", "model": "linuxbox-model", "task": "lru", "secs": 353, "score": "5/5"},
            {"time": "11:51", "model": "deepseek", "task": "toi", "secs": 420, "score": "no answer"},
        ]
        tasks, grid = bench_grid(rows)
        self.assertEqual(tasks, ["lru", "toi"])
        self.assertEqual(grid, [("linuxbox-model", [("5/5", 353, "good"), None]),
                                ("deepseek", [None, ("no answer", 420, "bad")])])

    def test_bench_tone(self):
        from status import bench_tone
        self.assertEqual([bench_tone(x) for x in ("5/5", "3/5", "5/5 late", "fail", "no answer")],
                         ["good", "warn", "warn", "bad", "bad"])

    def test_gate_state(self):
        # Dec 29: read from the lane state; the end of another repo's gate log has no "GATE PASS", so a done gate read "running".
        from status import gate_state
        log = ["11-18 11:26:07 started main gate on 27e7f8371", "11-18 12:00:01 cleanup: x",
               "11-18 12:22:35 started main gate on 680b05a72"]
        sha = "680b05a72aaaa"
        self.assertEqual(gate_state({"main_checked": sha}, log), ("PASS", "680b05a7 · 12:22", "good"))
        self.assertEqual(gate_state({"main_checked": sha, "main_red": {"sha": sha}}, log), ("FAIL", "680b05a7 · 12:22", "bad"))
        self.assertEqual(gate_state({"main_checked": sha, "main_gate": {"sha": sha}}, log), ("running", "680b05a7 · 12:22", "warn"))
        self.assertEqual(gate_state({"main_checked": sha, "main_timeout_sha": sha}, log), ("timed out", "680b05a7 · 12:22", "bad"))
        self.assertEqual(gate_state({"main_checked": sha}, []), ("PASS", "680b05a7", "good"))  # an old start is out of the log
        self.assertEqual(gate_state({}, []), ("none", "no run yet", "idle"))

    def test_review_counts_today(self):
        from status import review_counts
        self.assertEqual(review_counts([{"reviews_today": {"day": "2026-11-18", "codex": 7, "claude": 8}}], "2026-11-18"),
                         (15, "claude 8 · codex 7"))
        self.assertEqual(review_counts([{"reviews_today": {"day": "2026-11-17", "codex": 7}}], "2026-11-18"), (0, "none yet"))


class BuilderTests(unittest.TestCase):
    def test_agent_counts(self):
        from status import agent_counts
        rows = [{"agent": "codex", "issue": "PLA-1"}, {"agent": "opencode", "issue": "PLA-2"}, {"agent": "codex", "issue": "PLA-3"}]
        self.assertEqual(agent_counts(rows, [("PLA-4", 3)]), "codex 3 · opencode 1")
        self.assertEqual(agent_counts([], []), "idle")

    def test_builder_rows(self):
        from status import builder_rows
        tiers = {"claude": {"exec": "opus"}, "codex": {"exec": "gpt-6.1-terra"},
                 "antigravity": {"exec": ("gemini-4-hydrogen", "medium")}, "opencode": {"exec": "opencode/deepseek-v4.1-flash-free"}}
        st = {"claude_ok": True, "codex_ok": False, "local_trial": 4, "agy": {"key": "PLA-9"}}
        rows = [{"agent": "claude", "issue": "PLA-1"}]
        got = builder_rows(rows, st, {"opencode/deepseek-v4.1-flash-free": "ok", "linuxbox/linuxbox-model": "down"}, tiers, now=0)
        self.assertEqual(got, [
            ("claude", "good", "1 working", "opus"),
            ("codex", "bad", "out", "gpt-6.1-terra"),
            ("antigravity", "good", "PLA-9", "gemini-4-hydrogen"),
            # The local trial ended 2026-11-21; a stale local_trial key in state shows nothing (owner asked what it meant).
            ("opencode", "good", "ready", "deepseek-v4.1-flash-free ok · linuxbox-model down"),
        ])


class TileLinkTests(unittest.TestCase):
    def test_tile_with_link_is_an_anchor(self):
        from status import tile
        self.assertTrue(tile("Open PRs", 2, "x", href="https://github.com/o/r/pulls").startswith('<a class="tile" href="https://github.com/o/r/pulls"'))
        self.assertTrue(tile("Open PRs", 2).startswith('<div class="tile"'))


class TestRunRowsTests(unittest.TestCase):
    TREE = """  PID  PPID COMMAND
  200     1 /bin/bash scripts/gate.sh
  201   200 /bin/bash scripts/sim-test.sh -only-testing:ApponeTests
  202   201 xcodebuild test -scheme Appone
  300    10 swift test -c release -Xswiftc -enable-testing --skip BalanceBot
  400    11 /bin/bash /Users/x/dev/forgewright/bench/run.sh linuxbox/linuxbox-model lru
  500    12 /bin/bash scripts/sim-test.sh -only-testing:ApponeTests/FeelTests
  501   500 xcodebuild test -scheme Appone
"""
    ETIME = {"200": "05:10", "300": "00:42", "400": "02:00", "500": "01:00"}
    CWD = {"200": "/Users/x/.cyrus/factory/main-gate", "300": "/Users/x/.cyrus/worktrees/PLA-348",
           "400": "/Users/x/dev/forgewright", "500": "/Users/x/.cyrus/factory/review-worktrees/PLA-77-ab12"}

    def test_one_row_per_top_level_test_run(self):
        from status import test_runs
        got = test_runs(self.TREE, self.ETIME.get, self.CWD.get)
        self.assertEqual(got, [
            ("main gate", "main", "checks main after a merge", "05:10"),
            ("GameCore tests", "PLA-348", "builder checks its change", "00:42"),
            ("model test", "linuxbox-model lru", "model comparison", "02:00"),
            ("simulator tests", "PLA-77 review", "reviewer checks the PR", "01:00"),
        ])

    def test_gate_in_issue_worktree_is_not_the_main_gate(self):
        from status import test_runs
        tree = "  PID  PPID COMMAND\n  600    13 /bin/bash scripts/gate.sh\n"
        self.assertEqual(test_runs(tree, {"600": "03:00"}.get, {"600": "/Users/x/.cyrus/worktrees/PLA-348"}.get),
                         [("full gate", "PLA-348", "builder checks its change", "03:00")])

    def test_text_that_only_mentions_a_script_is_not_a_test_run(self):
        from status import test_kind
        self.assertIsNone(test_kind("/bin/zsh -c cd x && python3 - <<EOF scripts/gate.sh swift test EOF"))
        self.assertEqual(test_kind("/bin/bash scripts/gate.sh"), "full gate")
        self.assertEqual(test_kind("/usr/bin/swift test -c release"), "GameCore tests")
        self.assertEqual(test_kind("/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild test -scheme P"), "simulator tests")

    def test_run_under_a_plain_shell_inside_a_gate_is_folded(self):
        from status import test_runs
        tree = ("  PID  PPID COMMAND\n  700    13 /bin/bash scripts/gate.sh\n  701   700 /bin/bash -c something\n"
                "  702   701 /usr/bin/swift test -c release\n")
        self.assertEqual(len(test_runs(tree, {}.get, {"700": "/x/worktrees/PLA-1"}.get)), 1)

    def test_none(self):
        from status import test_runs
        self.assertEqual(test_runs("  PID  PPID COMMAND\n", {}.get, {}.get), [])


class ProjectStatsTests(unittest.TestCase):
    def test_period_counts(self):
        import datetime
        from status import period_counts
        today = datetime.date(2026, 11, 18)
        days = [datetime.date(2026, 11, 18), datetime.date(2026, 11, 18), datetime.date(2026, 11, 12), datetime.date(2026, 11, 1)]
        self.assertEqual(period_counts(days, today), (2, 3, 4))

    def test_review_days(self):
        import datetime
        from status import review_days
        lines = ["11-18 10:13:15 review PR #308 (PLA-343): pass by antigravity",
                 "11-17 10:31:39 review PR #310 (PLA-344): fail by antigravity",
                 "11-18 10:31:41 review PR #310: fix round 1 sent to codex"]
        self.assertEqual(review_days(lines, 2026), {"pass": [datetime.date(2026, 11, 18)], "fail": [datetime.date(2026, 11, 17)]})

    def test_pr_days(self):
        import datetime
        from status import pr_days
        prs = [{"state": "MERGED", "mergedAt": "2026-11-18T16:49:35Z", "closedAt": "2026-11-18T16:49:35Z"},
               {"state": "CLOSED", "mergedAt": None, "closedAt": "2026-11-17T10:00:00Z"},
               {"state": "OPEN", "mergedAt": None, "closedAt": None}]
        self.assertEqual(pr_days(prs), {"merged": [datetime.date(2026, 11, 18)], "closed": [datetime.date(2026, 11, 17)]})


class BuilderIdleTests(unittest.TestCase):
    def test_idle_antigravity_reads_ready(self):
        from status import builder_rows
        got = builder_rows([], {}, {}, {"antigravity": {"exec": ("gemini-4-hydrogen", "medium")}}, now=0)
        self.assertEqual(got[0], ("antigravity", "good", "ready", "gemini-4-hydrogen"))


class PlanRoleTests(unittest.TestCase):
    def test_local_plan_worktree_is_a_plan_not_a_review(self):
        from status import agents
        ps = "  PID     ELAPSED COMMAND\n  900    00:20 /Users/x/.local/bin/claude -p --model sonnet --allowedTools Read,Grep,Glob\n"
        rows = agents(ps, {"900": "/Users/x/.cyrus/factory/review-worktrees/plan-ab12"}.get)
        self.assertEqual((rows[0]["agent"], rows[0]["role"]), ("claude", "plan"))


class LinearLineTests(unittest.TestCase):
    def test_linear_line(self):
        from status import linear_line
        ls = {"todo": 3, "in_progress": 2, "owner": 1, "cycle_hours": 1.1, "oldest": ["PLA-221", 2]}
        self.assertEqual(linear_line(ls), ("3 to do · 2 in progress · 1 wait for you", "oldest PLA-221, 2 d · median 1.1 h to done"))
        self.assertEqual(linear_line({}), ("", ""))


class FirstPassTests(unittest.TestCase):
    def test_first_review_per_issue_built_by_the_model(self):
        from status import first_pass
        log = ["11-18 12:08:26 dispatched PLA-347 to opencode (linuxbox/linuxbox-model)",
               "11-18 12:20:15 review PR #314 (PLA-347): pass by codex",
               "11-18 12:33:49 dispatched PLA-348 to opencode (linuxbox/linuxbox-model)",
               "11-18 12:45:53 review PR #315 (PLA-348): fail by codex",
               "11-18 13:03:09 review PR #315 (PLA-348): pass by antigravity",
               "11-18 12:40:00 dispatched PLA-349 to claude (opus)",
               "11-18 12:50:00 review PR #316 (PLA-349): pass by codex",
               "11-18 12:55:00 dispatched PLA-350 to opencode (linuxbox/linuxbox-model)"]
        self.assertEqual(first_pass(log, "linuxbox/linuxbox-model"), (1, 2))
        self.assertEqual(first_pass([], "x"), (0, 0))


class BuilderLogTests(unittest.TestCase):
    def test_first_pass_count_does_not_change_working_count(self):
        from status import builder_rows
        log = ["11-18 12:08:26 dispatched PLA-347 to opencode (linuxbox/linuxbox-model)",
               "11-18 12:20:15 review PR #314 (PLA-347): pass by codex"]
        got = builder_rows([], {}, {"linuxbox/linuxbox-model": "ok"}, {"opencode": {"exec": "linuxbox/linuxbox-model"}}, now=0, log=log)
        self.assertEqual(got[0][2], "ready")

    def test_dispatched_agent(self):
        from status import dispatched_agent
        log = ["11-18 06:22:10 dispatched PLA-331 to claude (sonnet)",
               "11-18 13:05:31 dispatched PLA-349 to claude (opus)",
               "11-18 13:06:00 review PR #316: fix round 1 sent to codex"]
        self.assertEqual(dispatched_agent(log, "PLA-349"), "claude")
        self.assertEqual(dispatched_agent(log, "PLA-1"), "agent")

    def test_busy_label_falls_back_to_the_issue_tags(self):
        # Owner, Nov 25: PLA-715 showed "agent"; heal woke it, so review.log has no dispatch line for it.
        from status import busy_label
        self.assertEqual(busy_label([], "PLA-715", "[model=sonnet] [agent=claude]"), "claude sonnet")
        self.assertEqual(busy_label([], "PLA-715", None), "claude")
        log = ["11-25 09:00:00 dispatched PLA-664 to codex (luna)"]
        self.assertEqual(busy_label(log, "PLA-664", "[agent=claude]"), "codex")

    def test_dispatch_log_reads_every_factory(self):
        # Owner, Nov 25: Appfive tasks showed a bare "agent" tag; their dispatch lines are in review-appfive.log.
        import tempfile, pathlib, status
        from status import dispatch_log, dispatched_agent
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "review.log").write_text("11-25 08:00:00 dispatched PLA-538 to claude (sonnet)\n")
        (d / "review-appfive.log").write_text("11-25 09:00:00 dispatched PLA-719 to claude (sonnet)\n")
        log = dispatch_log(d)
        self.assertEqual(dispatched_agent(log, "PLA-719"), "claude")
        self.assertEqual(dispatched_agent(log, "PLA-538"), "claude")


class QueuedSessionTests(unittest.TestCase):
    LOG = """2026-11-19T14:02:29.262Z [INFO ] [EdgeWorker] {session=ee86a843, issue=PLA-359} Building initial prompt for issue PLA-359
2026-11-19T14:02:29.278Z [INFO ] [CLI] Started session for issue 5964 in repository d51e
2026-11-19T14:02:29.278Z [INFO ] [EdgeWorker] Session start queued: 4 running at the maxConcurrentSessions limit of 4, 3 waiting
2026-11-19T14:03:06.962Z [INFO ] [EdgeWorker] {session=a990f216, issue=PLA-363} Building initial prompt for issue PLA-363
2026-11-19T14:03:07.070Z [INFO ] [EdgeWorker] Session start queued: 4 running at the maxConcurrentSessions limit of 4, 3 waiting
2026-11-19T14:05:00.000Z [INFO ] [EdgeWorker] {session=a990f216, platform=linear, issue=PLA-363} [event:message_emitted] {"messageType":"system"}
"""

    def test_queued_until_its_session_logs_again(self):
        from status import queued_sessions
        got = queued_sessions(self.LOG)
        self.assertEqual([k for k, _ in got], ["PLA-359"])
        self.assertEqual(got[0][1], "2026-11-19T14:02:29")


class QueuedLabelTests(unittest.TestCase):
    def test_label_comes_from_current_issue_tags(self):
        from status import current_builder
        self.assertEqual(current_builder("## Description\n\\[agent=opencode\\]\n[model=opencode/deepseek-v4.1-flash-free]\n"), "opencode")
        self.assertEqual(current_builder("## Description\n[model=opus]\n\nPaint."), "claude opus")
        self.assertEqual(current_builder("## Description\n[agent=antigravity]\n"), "claude")  # Cyrus runs Claude for it

    def test_one_entry_per_issue_with_oldest_time(self):
        from status import queued_by_issue
        self.assertEqual(queued_by_issue([("PLA-363", "t1"), ("PLA-359", "t0"), ("PLA-363", "t2")]),
                         [("PLA-363", "t1", 2), ("PLA-359", "t0", 1)])


class QueuedLabelLatestTests(unittest.TestCase):
    def test_latest_agent_tag_wins(self):
        from status import current_builder
        md = "## Description\n[agent=antigravity]\n\n## Comments\n@examplefactory [agent=claude] The review failed."
        self.assertEqual(current_builder(md), "claude")

    def test_minutes_never_negative(self):
        from status import queued_minutes
        self.assertEqual(queued_minutes("2026-11-19T16:00:30", now=1795104010.0), 0)


class SupervisorEntriesTests(unittest.TestCase):
    """2026-12-01: the owner wants to see what woken supervisors found and did, on the dashboard."""

    def test_newest_entry_first_and_report_lines_stay_together(self):
        from status import supervisor_entries
        lines = ["12-01 07:00 woke for: appone#7 is ready",
                 "12-01 07:09 report: PR #7 merged.", "Main is green.",
                 "12-01 09:15 woke for: appone main is red (PLA-9)"]
        self.assertEqual(supervisor_entries(lines), [
            "12-01 09:15 woke for: appone main is red (PLA-9)",
            "12-01 07:09 report: PR #7 merged.\nMain is green.",
            "12-01 07:00 woke for: appone#7 is ready"])

    def test_keeps_the_last_n(self):
        from status import supervisor_entries
        lines = [f"12-01 07:{i:02d} woke for: x{i}" for i in range(20)]
        self.assertEqual(len(supervisor_entries(lines, n=8)), 8)
        self.assertTrue(supervisor_entries(lines, n=8)[0].endswith("x19"))


class GrokRetiredStatusTests(unittest.TestCase):
    """Owner 2026-12-01: Grok is retired; the Builders card must not list it."""

    def test_no_grok_row_even_when_tiers_have_it(self):
        from status import builder_rows
        tiers = {"claude": {"exec": "opus"}, "grok": {"exec": ("grok-4.7", "medium")}}
        got = builder_rows([], {"claude_ok": True, "grok_ok": True}, {}, tiers, now=0)
        self.assertNotIn("grok", [r[0] for r in got])


class PrCacheTests(unittest.TestCase):
    def test_failed_pr_fetch_drops_the_old_list_and_keeps_the_error(self):
        import status
        old = status.run
        try:
            status._prs.update(at=0, text="#1 old", list=[({"number": 1}, "pass")], err="")
            status.run = lambda *a, **k: "(Command timed out after 10 seconds)"
            status.prs()
            self.assertEqual(status._prs["list"], [])
            self.assertIn("timed out", status._prs["err"])
        finally:
            status.run = old
            status._prs.update(at=0, text="", list=[], err="")


class QuietDotsTests(unittest.TestCase):
    """Owner 2026-12-07 (LLM UI smells, smell 3): a dot shows only a bad state, never a normal one."""

    def test_service_pill_has_a_dot_only_when_down(self):
        from status import service_pill
        self.assertNotIn("dot", service_pill("cyrus", "on"))
        self.assertNotIn("dot", service_pill("review", "idle"))  # waits for its timer: normal
        self.assertIn('class="dot off"', service_pill("tunnel", "off"))

    def test_builder_dot_only_when_out(self):
        from status import builder_dot
        for tone in ("good", ""):  # an empty slot keeps the row's grid columns
            self.assertIn('class="dot blank"', builder_dot(tone))
            self.assertNotIn("dot off", builder_dot(tone))
        self.assertIn('class="dot off"', builder_dot("bad"))

    def test_no_tests_running_heading_when_none_run(self):
        from status import tests_heading
        self.assertEqual(tests_heading([]), "")
        self.assertIn("Tests running · 2", tests_heading([1, 2]))


class AllLanesTests(unittest.TestCase):
    """Owner 2026-12-16: the factory page is Forgewright's and covers every project, not only Riveting."""

    def test_open_prs_come_from_every_report_repo_and_name_their_repo(self):
        import status
        old_run, old_status, old_repos = status.run, status.pr_status, status.REPOS
        calls = []
        def fake_run(*a, **k):
            calls.append(a)
            repo = a[a.index("-R") + 1]
            return json.dumps([{"number": 7, "title": "t", "labels": [], "mergeable": "MERGEABLE",
                                "isDraft": False, "headRefOid": "abc"}]) if repo.endswith("boxcart") else "[]"
        try:
            status.REPOS = ["o/pegforge", "o/boxcart"]
            status.run, status.pr_status = fake_run, lambda sha, repo=None: "pass"
            status._prs.update(at=0, text="", list=[], err="")
            status.prs()
            self.assertEqual({c[c.index("-R") + 1] for c in calls if "-R" in c}, {"o/pegforge", "o/boxcart"})
            pr, _ = status._prs["list"][0]
            self.assertEqual(pr["repo"], "o/boxcart")
        finally:
            status.run, status.pr_status, status.REPOS = old_run, old_status, old_repos
            status._prs.update(at=0, text="", list=[], err="")

    def test_page_title_is_the_factory_title(self):
        import localcfg
        self.assertEqual(localcfg.TITLE, "Forgewright")

    def test_factory_log_merges_every_lane_newest_first_with_its_lane(self):
        import status, tempfile, pathlib
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "review.log").write_text("12-16 07:00:00 riveting line\n")
        (d / "review-jukedrops.log").write_text("12-16 07:05:00 juke line\n")
        got = status.lane_log(d, 10)
        self.assertEqual(got, ["12-16 07:05:00 jukedrops: juke line", "12-16 07:00:00 riveting line"])


class ProjectTableTests(unittest.TestCase):
    """Owner 2026-12-29: the Project panel showed only the primary project."""

    def lanes(self):
        import pathlib, status, tempfile
        d = pathlib.Path(tempfile.mkdtemp())
        day = "12-29"
        (d / "state.json").write_text(json.dumps({"main_checked": "abcdef123", "linear_stats": {"project": "Shop", "todo": 1, "in_progress": 2, "owner": 3,
                                                                   "done_today": 4, "done_7d": 5}}))
        (d / "state-other.json").write_text(json.dumps({"main_red": {"sha": "fedcba321"}, "linear_stats": {"todo": 0, "in_progress": 0, "owner": 0,
                                                                         "done_today": 7, "done_7d": 8}}))
        (d / "review.log").write_text(f"{day} 07:00:00 review PR #1 (PLA-1): pass by codex\n{day} 07:01:00 started main gate on abcdef123\n")
        (d / "review-other.log").write_text(f"{day} 07:00:00 review PR #2 (PLA-2): fail by codex\n{day} 07:02:00 started main gate on fedcba321\n")
        return status.project_lanes(["o/shop", "o/other", "o/extra"], {"shop": "state.json", "other": "state-other.json"}, d)

    def test_each_repo_has_its_own_state_log_and_gate(self):
        shop, other, extra = self.lanes()
        self.assertEqual([x["name"] for x in (shop, other, extra)], ["Shop", "Other", "Extra"])
        self.assertEqual((shop["gate"][0], other["gate"][0], extra["gate"][0]), ("PASS", "FAIL", "none"))
        self.assertIn("PR #1 ", shop["log"][0])
        self.assertIn("PR #2 ", other["log"][0])
        self.assertEqual((extra["st"], extra["log"]), ({}, []))  # a repo with no lane still has a row

    def test_table_has_a_row_with_its_own_numbers_per_project(self):
        import datetime
        from status import project_table
        today = datetime.date(2026, 12, 29)
        data = {"o/shop": {"prs": [{"state": "MERGED", "mergedAt": "2026-12-29T18:00:00Z"}], "uploads": [today],
                           "testflight": "41", "store": "1.2 (40) · ready for sale", "local": "42"}}
        got = project_table(self.lanes(), data, today)
        self.assertIn("Shop", got)
        self.assertIn("Other", got)
        self.assertIn("Extra", got)
        # Other (8 today: 1 review + 7 done) sorts ahead of Shop (7 today: 1 review + 1 PR + 4 done + 1 upload).
        self.assertLess(got.index("Other"), got.index("Shop"))
        self.assertLess(got.index("Shop"), got.index("Extra"))
        for want in (">41<", "next 42", "1.2 (40)", "1 to do", "2 in progress", "3 wait for you", "8 in 7 days", "FAIL"):
            self.assertIn(want, got)

    def test_projects_sort_by_activity_and_collapse_7d_inactive(self):
        import datetime
        from status import project_table
        today = datetime.date(2026, 12, 29)
        week_ago = today - datetime.timedelta(days=3)
        lanes = [
            {"name": "Quiet", "repo": "o/quiet", "st": {"linear_stats": {"todo": 0, "in_progress": 0, "owner": 0, "done_today": 0, "done_7d": 0}},
             "log": [], "gate": ("PASS", "a", "good")},
            {"name": "WeekOnly", "repo": "o/week", "st": {"linear_stats": {"todo": 0, "in_progress": 0, "owner": 0, "done_today": 0, "done_7d": 4}},
             "log": [], "gate": ("PASS", "b", "good")},
            {"name": "Hot", "repo": "o/hot", "st": {"linear_stats": {"todo": 0, "in_progress": 1, "owner": 0, "done_today": 3, "done_7d": 5}},
             "log": [], "gate": ("PASS", "c", "good")},
            {"name": "Old", "repo": "o/old", "st": {"linear_stats": {"todo": 0, "in_progress": 2, "owner": 0, "done_today": 0, "done_7d": 0}},
             "log": [], "gate": ("none", "", "idle")},
        ]
        data = {
            "o/week": {"prs": [{"state": "MERGED", "mergedAt": f"{week_ago}T12:00:00Z"}], "testflight": "–", "store": "–"},
            "o/hot": {"prs": [{"state": "MERGED", "mergedAt": f"{today}T12:00:00Z"}], "testflight": "–", "store": "–"},
            "o/quiet": {"prs": [], "testflight": "–", "store": "–"},
            "o/old": {"prs": [], "testflight": "–", "store": "–"},
        }
        got = project_table(lanes, data, today)
        # Active rows sorted by today activity then 7-day activity: Hot -> WeekOnly.
        self.assertLess(got.index("Hot"), got.index("WeekOnly"))
        # Inactive (0 activity in 7 days: Quiet, Old) live in a collapsed tbody with a toggle control.
        self.assertIn('id="inactive-projects" hidden', got)
        self.assertIn("2 inactive (7+ days)", got)
        inactive_section = got.split('id="inactive-projects" hidden')[1]
        self.assertIn("Quiet", inactive_section)
        self.assertIn("Old", inactive_section)
        self.assertNotIn("Hot", inactive_section)
        self.assertNotIn("WeekOnly", inactive_section)

    def test_main_gate_tile_names_the_worst_projects(self):
        from status import gate_overview
        lane = lambda n, v, t: {"name": n, "gate": (v, "abc · 07:00", t)}
        ok, bad, run, none = lane("A", "PASS", "good"), lane("B", "FAIL", "bad"), lane("C", "running", "warn"), lane("D", "none", "idle")
        self.assertEqual(gate_overview([ok, bad, run]), ("FAIL", "B", "bad"))
        self.assertEqual(gate_overview([ok, run, none]), ("running", "C", "warn"))
        self.assertEqual(gate_overview([ok, none]), ("PASS", "1 project", "good"))
        self.assertEqual(gate_overview([ok, lane("E", "timed out", "bad")]), ("timed out", "E", "bad"))
        self.assertEqual(gate_overview([none]), ("none", "no run yet", "idle"))

    def test_reviews_today_sums_every_lane(self):
        from status import review_counts
        lanes = [{"reviews_today": {"day": "d", "codex": 7}}, {"reviews_today": {"day": "d", "codex": 1, "claude": 2}},
                 {"reviews_today": {"day": "old", "claude": 9}}]
        self.assertEqual(review_counts(lanes, "d"), (10, "claude 2 · codex 8"))

    def test_store_app_ids_per_repo(self):
        from status import store_apps
        self.assertEqual(store_apps("shop:11,other:22", "shop", "9"), {"shop": "11", "other": "22"})
        self.assertEqual(store_apps("", "shop", "9"), {"shop": "9"})  # the old single setting still works
        self.assertEqual(store_apps("", "shop", ""), {})


class LaneModelHealthTest(unittest.TestCase):
    def test_newest_probe_from_any_lane_decides(self):
        from status import lane_model_health
        riveting = {}
        jukedrops = {"model_down": {"k": 900}, "model_probed": {"k": 500, "b": 700}}
        songed = {"model_down": {"b": 400}, "model_probed": {"b": 300, "k": 100}}
        st = lane_model_health([riveting, jukedrops, songed])
        rows = dict(model_states(st, 800, ["k", "b", "never"]))
        self.assertTrue(rows["k"].startswith("down until "))
        self.assertEqual(rows["b"], "ok")
        self.assertEqual(rows["never"], "not checked")


class CardLineTests(unittest.TestCase):
    # 2026-12-19: agent cards showed "- **timeout**: 590000" and "- **links**: [object Object],[object Object]".
    def test_card_shows_the_tool_and_its_command_not_a_raw_parameter(self):
        log = ["### 15:57:00 - Tool: Bash", "", "- **command**: cd ~/w && swift test --filter X", "- **timeout**: 590000", ""]
        self.assertEqual(card_line(log), "Bash: cd ~/w && swift test --filter X")

    def test_card_prefers_a_description_and_skips_object_dumps(self):
        log = ["### 15:57:21 - Tool: mcp__linear__save_issue", "", "- **id**: PLA-1530", "- **state**: Done",
               "- **links**: [object Object],[object Object]"]
        self.assertEqual(card_line(log), "mcp__linear__save_issue: PLA-1530")
        log = ["### 15:57:10 - Tool: Bash", "- **command**: gh pr close 15", "- **description**: Close PR 15"]
        self.assertEqual(card_line(log), "Bash: Close PR 15")

    def test_card_shows_the_last_response_text(self):
        log = ["### 15:57:00 - Tool: Bash", "- **command**: ls", "", "## 15:57:46 - Claude Response", "",
               "Updating the AI test to report what the AI did."]
        self.assertEqual(card_line(log), "Updating the AI test to report what the AI did.")


class ReviewHealthTests(unittest.TestCase):
    def test_review_health_aggregates_fail_rate_top_kinds_and_reviewers(self):
        from status import review_health
        now = 1_800_000_000
        lanes = [
            {"reviews": [[now - 100, "PLA-1", "fail", "v1", ["pre-check", "tests"]],
                         [now - 200, "PLA-2", "pass", "v1", []],
                         [now - 10 * 86400, "PLA-0", "fail", "v0", ["old"]]],
             "reviewer_verdicts": [[now - 100, "codex", "claude", "fail", ["tests"]],
                                   [now - 200, "antigravity", "claude", "pass", []]]},
            {"reviews": [[now - 300, "PLA-3", "fail", "v1", ["tests"]]],
             "reviewer_verdicts": [[now - 300, "codex", "antigravity", "fail", ["tests"]]]},
        ]
        parts = review_health(lanes, now)
        joined = " | ".join(parts)
        self.assertIn("67% fail (2/3)", joined)
        self.assertIn("tests 2", joined)
        self.assertIn("codex 100% (2/2)", joined)
        self.assertIn("antigravity 0% (0/1)", joined)
        self.assertNotIn("old", joined)


class OwnerInboxTests(unittest.TestCase):
    def test_owner_inbox_filters_needs_owner_and_validates_token(self):
        from status import owner_inbox_prs, run_inbox_action
        pr_list = [
            ({"number": 10, "repo": "o/r", "title": "Sound PR", "labels": [{"name": "needs-owner"}]}, "pass"),
            ({"number": 11, "repo": "o/r", "title": "Normal PR", "labels": []}, "pass"),
        ]
        self.assertEqual([p["number"] for p, _ in owner_inbox_prs(pr_list)], [10])
        ran = []
        ok, msg = run_inbox_action("approve", "o/r", "10", "bad", "good", runner=lambda *a: ran.append(a))
        self.assertFalse(ok)
        self.assertEqual(ran, [])
        ok, msg = run_inbox_action("approve", "o/r", "10", "good", "good", runner=lambda *a: ran.append(a) or "")
        self.assertTrue(ok)
        self.assertEqual(ran[0][:4], ("gh", "pr", "merge", "10"))

    def test_needs_you_and_pr_links_open_in_new_tab(self):
        import pathlib
        src = (pathlib.Path(__file__).resolve().parent.parent / "mac" / "status.py").read_text()
        self.assertIn('/pull/{pr["number"]}" target="_blank" rel="noopener">#{pr["number"]}</a>', src)
