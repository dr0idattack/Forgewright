"""The factory runs a card's Acceptance commands and puts the output in the PR body (forgewright#2)."""
import subprocess
import unittest
from unittest import mock

import review
from test_lanes import load_review

CARD = """## Task
Do it.

## Acceptance (seed)
`uv run pytest tools/tests`; `check_assets`; `--smoke` and `--skilltest captain` pass; prints `TEST_RESULT PASS`.

## Local model plan
1. Check: `uv run tools/other.py`
"""


class Commands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_review("demogame")

    def test_additional_acceptance_runs_concrete_checks(self):
        card = "## Also in Acceptance\n- `--smoke`\n- `--playthrough --mission <id>`\n"
        self.assertEqual(self.r.acceptance_commands(card), [
            "timeout 120 ~/tools/godot --headless --path . -- --smoke"])

    def test_bold_acceptance_stops_at_next_section(self):
        card = ("**Acceptance**\n```bash\ntimeout 120 uv run pytest tests\n```\n"
                "**Notes**\n`uv run other.py`\n")
        self.assertEqual(self.r.acceptance_commands(card), ["timeout 120 uv run pytest tests"])

    def test_plain_colon_h3_and_bold_colon_acceptance_headings(self):
        plain = (
            "Context:\n- Something.\n\n"
            "Acceptance:\n"
            "- Update `tools/gen_asset.py` and `tools/tests/test_anim.py`.\n"
            "- Run `tools/run_tests.sh --all` and verify `--view3dtest`, `--t objectives`, and `--smoke` pass.\n\n"
            "Notes:\n"
            "- `uv run tools/never.py`\n"
        )
        self.assertEqual(self.r.acceptance_commands(plain), [
            "tools/run_tests.sh --all",
            "timeout 120 ~/tools/godot --headless --path . -- --view3dtest",
            "timeout 120 ~/tools/godot --headless --path . -- --t objectives",
            "timeout 120 ~/tools/godot --headless --path . -- --smoke",
        ])
        self.assertEqual(
            self.r.acceptance_commands("### Acceptance\n- `--t special`\n### Notes\n- `--smoke`\n"),
            ["timeout 120 ~/tools/godot --headless --path . -- --t special"],
        )
        self.assertEqual(
            self.r.acceptance_commands("**Acceptance:**\n- `--t npc`\n**Notes:**\n- `--smoke`\n"),
            ["timeout 120 ~/tools/godot --headless --path . -- --t npc"],
        )

    def test_followup_acceptance_skips_sub_option_flags(self):
        sec = self.r.followup_acceptance(
            "Validate at most one of `--all`, `--party`, and `--party-index` is passed; verify `--t sweep` passes."
        )
        self.assertNotIn("--party", sec)
        self.assertNotIn("--party-index", sec)
        self.assertIn("- `--t sweep`", sec)

    def test_aliases_modes_and_plain_commands(self):
        self.assertEqual(self.r.acceptance_commands(CARD), [
            "uv run pytest tools/tests", "uv run tools/check_assets.py",
            "timeout 120 ~/tools/godot --headless --path . -- --smoke",
            "timeout 120 ~/tools/godot --headless --path . -- --skilltest captain"])

    def test_fenced_block_and_bare_command_lines(self):
        """Cards #266, #267, #272 listed their checks in a ```bash block: the factory ran none of them, so
        --view3dtest, --combattest and --kit reached review as "author-reported only" (DR PRs #282, #283, #284)."""
        card = ("## Acceptance\n```bash\nuv run pytest tools/tests\n# parse check\n"
                "~/tools/godot --headless --path . --quit\n```\n"
                "~/tools/godot --headless --path . -- --view3dtest\n"
                "- `--kit sparkwright` prints `TEST_RESULT PASS`\n"
                "tests must pass before the PR; test the drone by eye.\n\n## Notes\n```\nuv run tools/never.py\n```\n")
        self.assertEqual(self.r.acceptance_commands(card), [
            "uv run pytest tools/tests", "~/tools/godot --headless --path . --quit",
            "~/tools/godot --headless --path . -- --view3dtest",
            "timeout 120 ~/tools/godot --headless --path . -- --kit sparkwright"])

    def test_a_default_is_not_run_twice_when_the_card_lists_it_without_timeout(self):
        r = self.r
        ran = []
        card = "## Acceptance\n```bash\n~/tools/godot --headless --path . --quit\n~/tools/godot --headless --path . -- --smoke\n```\n"
        with mock.patch.object(r, "doing", lambda *a, **k: None), \
             mock.patch.object(r, "sh", lambda *a, **k: mock.Mock(stdout="abc\n")):
            r.run_acceptance("/t", card, runner=lambda c: ran.append(c) or mock.Mock(returncode=0, stdout="", stderr=""))
        self.assertEqual(len([c for c in ran if c.endswith("--path . --quit")]), 1)
        self.assertEqual(len([c for c in ran if c.endswith("-- --smoke")]), 1)
        self.assertIn("uv run pytest tools/tests", ran)

    def test_a_blocked_build_does_not_close_its_card(self):
        """DR PR #284 ended in BLOCKED: with the model missing, and its body still said Closes #267 (also #256)."""
        _, body = self.r.agy_pr_text("DR-267", "Sparkwright", ["DR-267: build entry"],
                                     "Made the build entry.\n\nBLOCKED: the image server refused the 3D job", "m")
        self.assertTrue(body.startswith("Refs #267\n"))
        self.assertNotIn("Closes #267", body)
        _, body = self.r.agy_pr_text("DR-254", "By ear", ["DR-254: note"], "The body must say **`Refs #254`**.", "m")
        self.assertTrue(body.startswith("Refs #254\n"))
        _, body = self.r.agy_pr_text("DR-5", "Thing", ["DR-5: add"], "Not blocked. Refs #77 for context.", "m")
        self.assertTrue(body.startswith("Closes #5\n"))

    def test_a_card_timeout_longer_than_the_default_is_honoured(self):
        """Cards asked for `timeout 1800 ... --t actsweep`; the factory killed it at 600 s and four reviews
        failed on "no result after 600 seconds"."""
        self.assertEqual(self.r.command_timeout("timeout 1800 ~/tools/godot -- --t actsweep"), 1830)
        self.assertEqual(self.r.command_timeout("timeout 60 uv run pytest"), self.r.ACCEPTANCE_TIMEOUT)
        self.assertEqual(self.r.command_timeout("uv run pytest"), self.r.ACCEPTANCE_TIMEOUT)
        self.assertEqual(self.r.command_timeout("timeout 99999 x"), self.r.ACCEPTANCE_TIMEOUT_MAX)

    def test_no_acceptance_section_runs_nothing(self):
        self.assertEqual(self.r.acceptance_commands("## Task\n`uv run x`"), [])

    def test_followup_acceptance_extracts_test_flags_and_aliases(self):
        # DR-941 (PR #943): follow-up prose named "Run --picktest and --t book." without backticks.
        sec = self.r.followup_acceptance("Authorize scripts/core/pick_test.gd. Run --picktest and --t book. Check git diff --stat.")
        self.assertIn("## Acceptance", sec)
        self.assertIn("- `--picktest`", sec)
        self.assertIn("- `--t book`", sec)
        self.assertNotIn("--stat", sec)
        cmds = self.r.acceptance_commands("PR #939 is merged.\n\nFollow-up from PR #939" + sec)
        self.assertEqual(cmds, [
            "timeout 120 ~/tools/godot --headless --path . -- --picktest",
            "timeout 120 ~/tools/godot --headless --path . -- --t book",
        ])

    def test_leading_double_dash_is_not_doubled_and_headless_skips_shot(self):
        card = "## Acceptance\n- `-- --t autosave`\n- `-- --picktest`\n- `--`\n- `--shot creatures`\n"
        self.assertEqual(self.r.acceptance_commands(card), [
            "timeout 120 ~/tools/godot --headless --path . -- --t autosave",
            "timeout 120 ~/tools/godot --headless --path . -- --picktest",
        ])

    def test_followup_acceptance_skips_all_and_headless_shot(self):
        sec = self.r.followup_acceptance(
            "Fix suites so tools/run_tests.sh --all passes. Verify `-- --t autosave` and `--shot party`."
        )
        self.assertNotIn("--all", sec)
        self.assertNotIn("--shot", sec)
        cmds = self.r.acceptance_commands("PR #10 is merged.\n\nFollow-up from PR #10" + sec)
        self.assertEqual(cmds, ["timeout 120 ~/tools/godot --headless --path . -- --t autosave"])

    def test_headless_skips_gpu_only_perf_and_bench(self):
        import os, tempfile
        card = (
            "## Acceptance\n"
            "- `--t perf`\n"
            "- `--t perf --mission m1 --frames 120`\n"
            "- `--bench`\n"
            "- `--t autosave`\n"
            "- `perf_test`\n"
        )
        self.assertEqual(self.r.acceptance_commands(card), [
            "timeout 120 ~/tools/godot --headless --path . -- --t autosave",
        ])
        sec = self.r.followup_acceptance(
            "Re-run `--t perf`, `--bench`, and --t perf after fixing `--t autosave`."
        )
        self.assertNotIn("--t perf", sec)
        self.assertNotIn("--bench", sec)
        self.assertIn("--t autosave", sec)
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "scripts/core"), exist_ok=True)
            with open(os.path.join(t, "scripts/core/perf_test.gd"), "w") as f:
                f.write("static func run() -> bool:\n\treturn true\n")
            fake_sh = lambda *a, **k: mock.Mock(returncode=0, stdout="scripts/core/perf_test.gd\n", stderr="")
            with mock.patch.object(self.r, "sh", fake_sh):
                self.assertEqual(self.r.branch_acceptance_commands(t, card), [])

    def test_section_block(self):
        r = self.r
        ran = []

        def runner(c):
            ran.append(c)
            if "smoke" in c:
                raise subprocess.TimeoutExpired(c, 600)
            fail = "skilltest" in c
            return mock.Mock(returncode=1 if fail else 0, stdout="\x1b[32mok\x1b[0m /tmp/wt/DR-1/x.gd\nTEST_RESULT " +
                             ("FAIL" if fail else "PASS"), stderr="warn")
        with mock.patch.object(r, "doing", lambda *a, **k: None), \
             mock.patch.object(r, "sh", lambda *a, **k: mock.Mock(stdout="abc1234\n")):
            text = r.run_acceptance("/tmp/wt/DR-1", CARD, runner=runner)
        self.assertEqual(ran[0], r.ACCEPTANCE_SETUP)
        self.assertIn("## Acceptance (run by the factory at abc1234)", text)
        self.assertIn("**PASS** `uv run pytest tools/tests` (exit 0)", text)
        self.assertIn("**FAIL** `timeout 120 ~/tools/godot --headless --path . -- --smoke` (exit timeout)", text)
        self.assertIn("**FAIL** `timeout 120 ~/tools/godot --headless --path . -- --skilltest captain` (exit 1)", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("/tmp/wt/DR-1", text)
        self.assertIn("ok x.gd", text)

    def test_card_without_checks_gets_the_project_defaults(self):
        r = self.r
        ran = []
        with mock.patch.object(r, "doing", lambda *a, **k: None), \
             mock.patch.object(r, "sh", lambda *a, **k: mock.Mock(stdout="abc1234\n")):
            text = r.run_acceptance("/tmp/wt/DR-1", "## Task\nFix the circle.",
                                    runner=lambda c: ran.append(c) or mock.Mock(returncode=0, stdout="ok", stderr=""))
        self.assertEqual(ran[1:], r.default_commands("/tmp/wt/DR-1"))
        self.assertIn("timeout 120 ~/tools/godot --headless --path . -- --smoke", ran)
        self.assertIn("the project's standard ones", text)

    def test_defaults_follow_the_cards_own_checks_once(self):
        r = self.r
        ran = []
        with mock.patch.object(r, "doing", lambda *a, **k: None), \
             mock.patch.object(r, "sh", lambda *a, **k: mock.Mock(stdout="abc\n")):
            text = r.run_acceptance("/t", CARD, runner=lambda c: ran.append(c) or mock.Mock(returncode=0, stdout="", stderr=""))
        own = r.acceptance_commands(CARD)
        self.assertEqual(ran[1:len(own) + 1], own)
        self.assertEqual(len(ran[1:]), len(set(ran[1:])))
        self.assertNotIn("standard ones", text)

    def test_run_acceptance_updates_doing_per_check(self):
        r = self.r
        notes = []
        with mock.patch.object(r, "doing", lambda text, *a, **k: notes.append(text)), \
             mock.patch.object(r, "sh", lambda *a, **k: mock.Mock(stdout="abc\n")):
            r.run_acceptance("/tmp/wt/DR-1", CARD, runner=lambda c: mock.Mock(returncode=0, stdout="", stderr=""))
        own = r.acceptance_commands(CARD)
        self.assertGreaterEqual(len(notes), len(own))
        self.assertTrue(any("pytest" in n for n in notes))

    def test_a_default_waits_for_the_file_it_needs(self):
        import tempfile, os
        r = self.r
        with tempfile.TemporaryDirectory() as t:
            self.assertFalse(any("--playthrough" in c for c in r.default_commands(t)))
            os.makedirs(os.path.join(t, "scripts/core"))
            open(os.path.join(t, "scripts/core/playthrough_test.gd"), "w").close()
            self.assertTrue(any("--fixed-fps 60 --path . -- --playthrough" in c for c in r.default_commands(t)))

    def test_playtest_video_waits_for_the_recorder(self):
        import tempfile
        r = self.r
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(r.playtest_video(t, "DR-5", runner=lambda c: 1 / 0), "")

    def test_playtest_video_uploads_and_links(self):
        import tempfile, os
        r = self.r
        with tempfile.TemporaryDirectory() as t, tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(t, "tools"))
            open(os.path.join(t, "tools/record_playthrough.sh"), "w").close()
            out = os.path.join(home, "media", "dr-5-abc1234.gif")

            def runner(c):
                open(out, "wb").write(b"GIF89a")
                return mock.Mock(returncode=0, stdout="GIF x 10 6", stderr="")
            uploaded = []
            with mock.patch.object(r, "HOME", home), mock.patch.object(r, "doing", lambda *a, **k: None), \
                 mock.patch.object(r, "sh", lambda *a, **k: mock.Mock(stdout="abc1234\n")):
                text = r.playtest_video(t, "DR-5", runner=runner, upload=lambda p: uploaded.append(p) or True)
                failed = r.playtest_video(t, "DR-5", runner=lambda c: mock.Mock(returncode=1, stdout="no frames", stderr=""),
                                          upload=lambda p: 1 / 0)
        self.assertEqual(uploaded, [out])
        self.assertIn("releases/download/playtest-media/dr-5-abc1234.gif", text)
        self.assertIn("## Playtest video", failed)
        self.assertIn("**FAIL**", failed)

    def test_evidence_images_are_shown_in_the_pr_body(self):
        """Builders committed review PNGs but did not show them; reviews failed on it (demogame #358 x3, #362, #442)."""
        import tempfile, os
        r = self.r
        names = "docs/review/hero_turntable.png\ndocs/screenshots/party.png\nassets/models/x.png\ndocs/review/notes.md\n"

        def sh(*a, **k):
            return mock.Mock(stdout=names if "--name-only" in a else "abc1234\n", returncode=0)
        uploaded = []
        with tempfile.TemporaryDirectory() as t, tempfile.TemporaryDirectory() as home:
            for n in names.split():
                os.makedirs(os.path.join(t, os.path.dirname(n)), exist_ok=True)
                open(os.path.join(t, n), "wb").write(b"x")
            with mock.patch.object(r, "sh", sh), mock.patch.object(r, "HOME", home):
                text = r.evidence_images(t, "DR-5", upload=lambda p: uploaded.append(os.path.basename(p)) or True)
                none = r.evidence_images(t, "DR-5", upload=lambda p: False)
        self.assertEqual(uploaded, ["dr-5-abc1234-hero_turntable.png", "dr-5-abc1234-party.png"])
        self.assertIn("## Images in this PR", text)
        self.assertIn("![docs/review/hero_turntable.png](https://github.com/", text)
        self.assertIn("releases/download/playtest-media/dr-5-abc1234-party.png", text)
        self.assertNotIn("x.png", text)
        self.assertIn("![docs/review/hero_turntable.png](https://github.com/", none)
        self.assertIn("/raw/abc1234/docs/review/hero_turntable.png)", none)
        self.assertNotIn("upload failed", none)

    def test_github_prompt_exempts_human_only_owner_steps(self):
        """Reviewers failed audio/playtest PRs for unsent owner-inbox or hands-on playtest steps an agent cannot do."""
        text = self.r.github_prompt("DR-5", "Playtest and gate new WAVs in Owner Inbox before merge.", 7)
        self.assertIn("owner inbox", text.lower())
        self.assertIn("playtest by hand", text.lower())
        self.assertIn("holds", text.lower())

    def _release_sh(self, tags, full):
        """A GitHub stand-in: `tags` exist, uploads to a tag in `full` fail as GitHub does at 1000 files."""
        calls = []

        def sh(*a, **k):
            calls.append(a)
            if a[:3] == ("gh", "release", "list"):
                return mock.Mock(returncode=0, stdout="".join(t + "\n" for t in tags), stderr="")
            if a[:3] == ("gh", "release", "create"):
                tags.append(a[3])
            if a[:3] == ("gh", "release", "upload") and a[3] in full:
                return mock.Mock(returncode=1, stdout="", stderr="HTTP 422\nfile_count limited to 1000 assets per release")
            return mock.Mock(returncode=0, stdout="", stderr="")
        return sh, calls

    def test_a_full_media_release_rolls_over_to_the_next(self):
        """GitHub stops at 1000 files per release: every image and GIF upload failed, and reviews failed on it."""
        r = self.r
        sh, calls = self._release_sh(["playtest-media", "v1"], {"playtest-media"})
        with mock.patch.object(r, "sh", sh):
            self.assertEqual(r.release_upload("/m/a.png"), "playtest-media-2")
            del calls[:]
            self.assertEqual(r.release_upload("/m/b.png"), "playtest-media-2")
        self.assertNotIn("playtest-media", [c[3] for c in calls if c[2] == "upload"], "the full release is not tried again")

    def test_media_release_is_created_on_first_use_and_other_errors_do_not_roll_over(self):
        r = self.r
        sh, calls = self._release_sh([], set())
        with mock.patch.object(r, "sh", sh):
            self.assertEqual(r.release_upload("/m/a.png"), "playtest-media")
        self.assertEqual(len([c for c in calls if c[2] == "create"]), 1)
        with mock.patch.object(r, "sh", lambda *a, **k: mock.Mock(returncode=1, stdout="", stderr="HTTP 502")):
            self.assertFalse(r.release_upload("/m/a.png"))

    def test_links_point_at_the_release_that_took_the_file(self):
        import tempfile, os
        r = self.r

        def sh(*a, **k):
            return mock.Mock(stdout="docs/review/a.png\n" if "--name-only" in a else "abc1234\n", returncode=0)
        with tempfile.TemporaryDirectory() as t, tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(t, "docs/review"))
            open(os.path.join(t, "docs/review/a.png"), "wb").write(b"x")
            with mock.patch.object(r, "sh", sh), mock.patch.object(r, "HOME", home):
                text = r.evidence_images(t, "DR-5", upload=lambda p: "playtest-media-2")
        self.assertIn("releases/download/playtest-media-2/dr-5-abc1234-a.png", text)

    def test_leftover_commit_follows_the_card_format(self):
        r = self.r
        self.assertEqual(r.leftover_message("DR-98", "M2-14b: Human Captain model + idle/walk sheet"),
                         "M2-14b (#98): Human Captain model + idle/walk sheet")
        self.assertEqual(r.leftover_message("DR-139", "Post wizard preview PNG"), "DR-139 (#139): Post wizard preview PNG")
        self.assertEqual(r.leftover_message("DR-5"), "DR-5: Antigravity changes (committed by the factory)")
        self.assertEqual(review.leftover_message("PLA-1", "M2: x"), "PLA-1: Antigravity changes (committed by the factory)")

    def test_marked_report_keeps_first_row_and_excludes_log(self):
        report = "BLOCKED: missing sample\n" + "row 1\n" + "sample\n" * 500
        log = "debug output\nBEGIN PR REPORT\n" + report + "END PR REPORT\ntrailing noise"
        _, body = self.r.agy_pr_text("T-5", "Thing", [], log, "m")
        self.assertIn(report.strip(), body)
        self.assertTrue(body.startswith("Refs #5"))
        self.assertNotIn("debug output", body)
        self.assertNotIn("trailing noise", body)

    def test_incomplete_or_oversized_report_does_not_close_issue(self):
        for text in ("partial", "x" * 24001 + "\nEND PR REPORT"):
            _, body = self.r.agy_pr_text("T-5", "Thing", [], "BEGIN PR REPORT\n" + text, "m")
            self.assertTrue(body.startswith("Refs #5"))
            self.assertIn("BLOCKED:", body)

    def test_long_summary_starts_on_a_whole_line(self):
        _, body = self.r.agy_pr_text("DR-5", "Thing", ["DR-5: add the thing"], "x" * 3000 + "\nlast line", "m")
        summary = body.split("## Summary\n\n")[1]
        self.assertTrue(summary.startswith("last line"))

    def test_pr_body_puts_checks_before_the_summary_and_cleans_it(self):
        _, body = self.r.agy_pr_text("DR-5", "Thing", ["DR-5: add the thing"], "\x1b[1mdone\x1b[0m in /home/me/x",
                                     "m", checks="## Acceptance (run by the factory at abc)\n\n**PASS** `x`")
        self.assertLess(body.index("## Acceptance"), body.index("## Summary"))
        self.assertNotIn("\x1b", body)
        self.assertIn("done in ~/x", body)

    def test_reviewer_is_told_the_output_is_real(self):
        self.assertIn("Acceptance (run by the factory", self.r.github_prompt("DR-5", "spec", 7))

    def test_branch_acceptance_runs_changed_gd_tests_named_tests_and_gdlint(self):
        import os, tempfile
        r = self.r
        ran = []
        card = (
            "## Acceptance\n"
            "- New GDScript test passes under `timeout 120 ~/tools/godot --headless --path . -- --t <test_name>`.\n"
            "- Existing `existing_suite_test` passes.\n"
            "- `gdlint` passes on all touched scripts.\n"
        )
        with tempfile.TemporaryDirectory() as t:
            files = {
                "scripts/core/new_feature_test.gd": "static func run() -> bool:\n\treturn true\n",
                "scripts/core/helper_render_test.gd": "func check() -> bool:\n\treturn true\n",
                "scripts/core/playthrough_test.gd": "static func run(_runner) -> bool:\n\treturn true\n",
                "scripts/core/existing_suite_test.gd": "static func run() -> bool:\n\treturn true\n",
                "scripts/world/foo.gd": "class_name Foo\n",
            }
            for rel, content in files.items():
                os.makedirs(os.path.join(t, os.path.dirname(rel)), exist_ok=True)
                with open(os.path.join(t, rel), "w") as f:
                    f.write(content)
            changed = (
                "scripts/core/new_feature_test.gd\n"
                "scripts/core/helper_render_test.gd\n"
                "scripts/core/playthrough_test.gd\n"
                "scripts/world/foo.gd\n"
            )
            def fake_sh(*args, **kwargs):
                if "diff" in args:
                    return mock.Mock(returncode=0, stdout=changed, stderr="")
                return mock.Mock(returncode=0, stdout="abc1234\n", stderr="")
            with mock.patch.object(r, "doing", lambda *a, **k: None), \
                 mock.patch.object(r, "sh", fake_sh):
                r.run_acceptance(t, card, runner=lambda c: ran.append(c) or mock.Mock(returncode=0, stdout="ok", stderr=""))
        self.assertIn("timeout 120 ~/tools/godot --headless --path . -- --t existing_suite", ran)
        self.assertIn("timeout 120 ~/tools/godot --headless --path . -- --t new_feature", ran)
        self.assertNotIn("timeout 120 ~/tools/godot --headless --path . -- --t helper_render", ran)
        self.assertNotIn("timeout 120 ~/tools/godot --headless --path . -- --t playthrough", ran)
        self.assertIn(
            "gdlint scripts/core/helper_render_test.gd scripts/core/new_feature_test.gd "
            "scripts/core/playthrough_test.gd scripts/world/foo.gd",
            ran,
        )

    def test_branch_acceptance_does_not_duplicate_explicit_checks(self):
        import os, tempfile
        r = self.r
        ran = []
        card = (
            "## Acceptance\n"
            "- `--t new_feature`\n"
            "- `gdlint scripts/world/foo.gd`\n"
        )
        with tempfile.TemporaryDirectory() as t:
            for rel, content in {
                "scripts/core/new_feature_test.gd": "static func run() -> bool:\n\treturn true\n",
                "scripts/world/foo.gd": "class_name Foo\n",
            }.items():
                os.makedirs(os.path.join(t, os.path.dirname(rel)), exist_ok=True)
                with open(os.path.join(t, rel), "w") as f:
                    f.write(content)
            def fake_sh(*args, **kwargs):
                if "diff" in args:
                    return mock.Mock(returncode=0, stdout="scripts/core/new_feature_test.gd\nscripts/world/foo.gd\n", stderr="")
                return mock.Mock(returncode=0, stdout="abc1234\n", stderr="")
            with mock.patch.object(r, "doing", lambda *a, **k: None), \
                 mock.patch.object(r, "sh", fake_sh):
                r.run_acceptance(t, card, runner=lambda c: ran.append(c) or mock.Mock(returncode=0, stdout="ok", stderr=""))
        self.assertEqual(len([c for c in ran if "--t new_feature" in c]), 1)
        self.assertEqual(len([c for c in ran if c.startswith("gdlint ")]), 1)


class LinearUnchanged(unittest.TestCase):
    def test_linear_runs_no_acceptance(self):
        self.assertEqual(review.run_acceptance("/t", CARD, runner=lambda c: 1 / 0), "")
        self.assertNotIn("run by the factory", review.prompt("PLA-1", "spec", 7) if review.BACKEND != "github" else "")


if __name__ == "__main__":
    unittest.main()
