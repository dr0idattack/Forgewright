import os
import struct
import tempfile
import unittest
import zlib
from unittest import mock

import pr_lint

SHA = "eb0cba8e1234567890abcdef1234567890abcdef"
GOOD = """Issue: PLA-801 Ravager powers

## Summary
- New `Appone/RavagerFX.swift`.
- Tests first: `ApponeTests/RavagerFXTests.swift` (3 tests) failed on the stub, then passed.

## Checks (head `eb0cba8e`, iPhone 17 Pro simulator)
- `scripts/gate.sh` - `GATE PASS` on head `eb0cba8e`.
- Earlier, on `1d0e212b`: `scripts/sim-test.sh -only-testing:ApponeTests/RavagerFXTests` passed.
- `scripts/balance.sh` - Not run (spending no time on balance).
- Physical device - Not run.

<!-- generated-by-cyrus -->
"""


def run(**kw):
    args = dict(body=GOOD, head_sha=SHA, changed_files=["Appone/RavagerFX.swift"],
                diff_text="+let x = 1\n", mergeable="MERGEABLE")
    args.update(kw)
    return pr_lint.lint(**args)


def png(color_type, corner_alpha=None, trns=False):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, color_type, 0, 0, 0))
    if trns:
        out += chunk(b"tRNS", b"\x00\x00")
    return out + chunk(b"IEND", b"")


class LintTests(unittest.TestCase):
    def test_good_body_has_no_findings(self):
        self.assertEqual(run(), [])

    def test_pending_flagged_but_not_spending(self):
        self.assertTrue(any("pending" in f.lower() for f in run(body=GOOD + "\nResult: PENDING\n")))
        self.assertTrue(any("todo" in f.lower() for f in run(body=GOOD + "\nTODO: tests\n")))
        self.assertTrue(any("tbd" in f.lower() for f in run(body=GOOD + "\ngate TBD\n")))

    def test_pending_as_a_code_word_is_not_a_result(self):
        # two PRs failed pre-check for prose: "a pending `play()` call", "any pending recovery offer"
        self.assertEqual(run(body=GOOD + "\nStop could stop a player before its pending `play()` call.\n"), [])
        self.assertEqual(run(body=GOOD + "\nOpen keeps any pending recovery offer.\n"), [])
        for status in ("Acceptance remains pending.", "Status: pending", "Merge pending review.", "Tests pending CI run."):
            self.assertTrue(any("pending" in f.lower() for f in run(body=GOOD + f"\n{status}\n")), status)

    def test_running_result_flagged(self):
        # a test still running is no result: a merged PR with "--filter SolverTests: running." broke main
        self.assertTrue(any("running" in f.lower() for f in run(body=GOOD + "\n- `swift test --filter SolverTests`: running.\n")))
        self.assertTrue(any("running" in f.lower() for f in run(body=GOOD + "\nBalance: still running\n")))
        self.assertEqual(run(body=GOOD + "\nThe music keeps running between levels.\n"), [])

    def test_failed_run_at_head_flagged(self):
        # a merged PR reported "at <head>: failed, 1 test, 1 failure" for the solver test and broke main
        line = "\n- `swift test --filter SolverTests` at eb0cba8e1234: failed, 1 test, 1 failure, 68 violations.\n"
        self.assertTrue(any("fails at the head" in f for f in run(body=GOOD + line)))
        self.assertTrue(any("fails at the head" in f for f in run(body=GOOD + "\n- `scripts/gate.sh` on `eb0cba8e`: TEST FAILED\n")))
        # red-first runs on old code, and passing runs at the head, are fine
        self.assertEqual(run(body=GOOD + "\n- On `1d0e212b` (old code) the new test failed: 1 failure.\n"), [])
        self.assertEqual(run(body=GOOD + "\n- `swift test` at `eb0cba8e`: 12 tests, 0 failures.\n"), [])

    def test_failed_run_at_another_commit_is_not_a_fail_at_the_head(self):
        # A fix-round report told of 3 old failures at a merge commit and named the head later in the same line.
        line = "\n- `swift test` at merge 90c4d16 had 373 tests and 3 failures. I fixed them at eb0cba8e: all pass.\n"
        self.assertEqual(run(body=GOOD + line), [])
        line = "\n- 12 passed at 90c4d16, then 3 failures at eb0cba8e.\n"  # the head follows the failure
        self.assertTrue(any("fails at the head" in f for f in run(body=GOOD + line)))

    def test_file_link_flagged(self):
        found = run(body=GOOD + "\nsee file:///tmp/x.png\n")
        self.assertTrue(any("file:///" in f and "--attach" in f and "docs/pr-evidence" not in f for f in found), found)

    def test_committed_pr_evidence_flagged(self):
        # PLA-1078: evidence lives in the PR (gh pr comment --attach), never in the repo
        for path in ["docs/pr-evidence/a/b.png", "docs/pr-evidence/c.mp4"]:
            self.assertTrue(any("Scratch file" in f for f in run(changed_files=[path])), path)

    def test_stale_sha_flagged(self):
        body = GOOD.replace("eb0cba8e", "aaaaaaaa")
        self.assertTrue(any("stale" in f.lower() for f in run(body=body)))

    def test_no_sha_flagged(self):
        body = "Summary\n`scripts/gate.sh` passed.\n"
        self.assertTrue(any("no head sha" in f.lower() for f in run(body=body)))

    def test_words_are_not_shas(self):
        self.assertEqual(run(body=GOOD + "\nSee defaced and 12345678 items.\n"), [])

    def test_no_gate_line_flagged(self):
        body = "Summary\nhead `eb0cba8e` tested.\n"
        self.assertTrue(any("test result" in f.lower() for f in run(body=body)))

    def test_android_gate_accepted(self):
        body = "Summary\n`./gradlew test` passed on `eb0cba8e`.\n"
        self.assertEqual(run(body=body), [])

    def test_body_none_skips_body_checks(self):
        self.assertEqual(run(body=None), [])

    def test_scratch_files_flagged(self):
        for name in ["output_art/a.png", "tmp/x.txt", "/tmp/x", "run.log", "foo/DerivedData/x",
                     "Appfive.xcodeproj/project.pbxproj", ".factory/ISSUE.md", "art/creature-contact-sheet.png",
                     ".bench_main/grid.png", ".baseline/out/summary.json", ".worktree/a.py",
                     ".tmp_run/out.txt", ".godot/imported/a.ctex"]:
            self.assertTrue(any("scratch" in f.lower() for f in run(changed_files=[name])), name)

    def test_tracked_files_not_scratch(self):
        for name in ["Appone.xcodeproj/project.pbxproj", "docs/art-reviews/x-contact-sheet.png",
                     "ApponeTests/RivetContactTests.swift", "Sources/Catalog.swift",
                     ".github/workflows/ci.yml", ".vscode/settings.json"]:
            self.assertEqual(run(changed_files=[name]), [], name)

    def test_many_scratch_files_summarized(self):
        files = [f".baseline/out/run_{i}.log" for i in range(25)]
        found = [f for f in run(changed_files=files) if "scratch" in f.lower()]
        self.assertEqual(len(found), 11, found)
        self.assertIn("15 more scratch files", found[-1])

    def test_conflict_markers_flagged(self):
        marker = "<" * 7 + " HEAD"
        self.assertTrue(any("conflict" in f.lower() for f in run(diff_text=f"+{marker}\n")))
        self.assertTrue(any("conflict" in f.lower() for f in run(diff_text=" " + marker + "\n+ok\n" + "+" + ">" * 7 + " main\n")))

    def test_marker_in_removed_line_ignored(self):
        self.assertEqual(run(diff_text="-" + "<" * 7 + " HEAD\n"), [])

    def test_conflicting_pr_flagged(self):
        self.assertTrue(any("conflict" in f.lower() for f in run(mergeable="CONFLICTING")))

    def test_agent_attribution_flagged(self):
        for text in ["Co-authored-by: X", "Generated with Tool", "\U0001F916 done"]:
            self.assertTrue(any("attribution" in f.lower() for f in run(body=GOOD + text)), text)

    def test_png_without_alpha_flagged(self):
        path = "Appone/Assets.xcassets/x-pose-idle.imageset/x.png"
        self.assertTrue(any("alpha" in f for f in run(changed_files=[path], image_paths={path: png(2)})))

    def test_png_with_alpha_ok(self):
        path = "Appone/Assets.xcassets/x-pose-idle.imageset/x.png"
        self.assertEqual(run(changed_files=[path], image_paths={path: png(6)}), [])
        self.assertEqual(run(changed_files=[path], image_paths={path: png(2, trns=True)}), [])

    def test_screenshots_and_non_creature_art_not_checked(self):
        for path in ["docs/screenshots/a.png", "Appone/Assets.xcassets/bg.imageset/bg.png"]:
            self.assertEqual(run(changed_files=[path], image_paths={path: png(2)}), [], path)

    def test_3d_texture_maps_not_checked(self):
        # UV texture maps of a 3D model are opaque by design; only cut-out sprites need alpha
        for path in ["assets/models/creatures/moth/moth_emissive.png",
                     "assets/models/creatures/moth/moth_base_color.png",
                     "assets/models/creatures/moth/moth_normal.png"]:
            with mock.patch.object(pr_lint, "corners_opaque", return_value=True):
                self.assertEqual(run(changed_files=[path], image_paths={path: png(2)}), [], path)
                self.assertEqual(run(changed_files=[path], image_paths={path: png(6)}), [], path)

    def test_opaque_corners_flagged_when_pillow_present(self):
        path = "Appone/Assets.xcassets/x-pose-idle.imageset/x.png"
        with mock.patch.object(pr_lint, "corners_opaque", return_value=True):
            self.assertTrue(any("border" in f for f in run(changed_files=[path], image_paths={path: png(6)})))

    def test_corner_check_skipped_without_pillow(self):
        with mock.patch.object(pr_lint, "Image", None):
            self.assertFalse(pr_lint.corners_opaque(png(6)))


    def test_new_test_must_run_in_its_own_class(self):
        """2026-12-07: Appfour PR #89 added a test to class PairLeadTests in ComboEffectsTests.swift but ran only
        `-only-testing:AppfourTests/ComboEffectsTests`, so the new test never ran and main went red (PLA-1226).
        The hunk header said `import XCTest`, so the class comes from the file."""
        path = "AppfourTests/ComboEffectsTests.swift"
        diff = (f'+++ b/{path}\n@@ -282,4 +282,50 @@ import XCTest\n     }}\n'
                '+    func testEffectsUseCachedTextures() throws {\n+    }\n')
        sources = {path: 'import XCTest\n@MainActor final class ComboEffectsTests: XCTestCase {\n    func testA() {}\n}\n'
                         '@MainActor final class PairLeadTests: XCTestCase {\n    func testB() {}\n'
                         '    func testEffectsUseCachedTextures() throws {\n    }\n}\n'}
        body = GOOD + "\n`scripts/sim-test.sh -only-testing:AppfourTests/ComboEffectsTests` passed at eb0cba8e.\n"
        found = run(body=body, changed_files=[path], diff_text=diff, sources=sources)
        self.assertTrue(any("PairLeadTests" in f for f in found), found)
        named = body + "-only-testing:AppfourTests/PairLeadTests ok\n"
        self.assertFalse(any("PairLeadTests" in f for f in run(body=named, diff_text=diff, sources=sources)))
        self.assertFalse(any("PairLeadTests" in f for f in run(body=None, diff_text=diff, sources=sources)))
        self.assertFalse(any("PairLeadTests" in f for f in run(body=body, diff_text=diff)))  # no source: no claim
        whole = GOOD.replace("/RavagerFXTests", "")  # the whole test target ran: every class ran
        self.assertFalse(any("PairLeadTests" in f for f in run(body=whole, diff_text=diff, sources=sources)))

    def test_read_sources_takes_only_swift_test_files(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "AppTests")); os.makedirs(os.path.join(d, "App"))
            for n in ("AppTests/A.swift", "App/B.swift", "AppTests/c.png"):
                open(os.path.join(d, n), "w").write("x")
            self.assertEqual(pr_lint.read_sources(["AppTests/A.swift", "App/B.swift", "AppTests/c.png", "AppTests/gone.swift"], d),
                             {"AppTests/A.swift": "x"})


class LocalTests(unittest.TestCase):
    def test_main_local_without_pr_skips_body(self):
        with mock.patch.object(pr_lint, "collect_local", return_value=(SHA, ["a.swift"], "+x\n", "MERGEABLE", {}, {})), \
             mock.patch.object(pr_lint, "pr_body") as body:
            self.assertEqual(pr_lint.main([]), 0)
            body.assert_not_called()

    def test_main_exit_one_on_findings(self):
        with mock.patch.object(pr_lint, "collect_local", return_value=(SHA, ["run.log"], "+x\n", "MERGEABLE", {}, {})), \
             mock.patch.object(pr_lint, "pr_body", return_value=GOOD):
            self.assertEqual(pr_lint.main(["--pr", "5", "--repo", "o/r"]), 1)


if __name__ == "__main__":
    unittest.main()


def test_lint_asks_for_targeted_test_results_not_the_full_gate():
    found = pr_lint.lint("Fixes it.", "abc1234def", ["a.swift"], "+x\n", None, {})
    text = " ".join(found)
    assert "gate.sh" not in text
    assert "sim-test.sh" in text


def test_an_all_digit_short_sha_matches_the_head():
    """2026-11-28: PR #639 head 35267908 has no hex letter, so the SHA regex skipped it and the body read as stale."""
    import pr_lint
    head = "35267908" + "a" * 32
    body = "`scripts/sim-test.sh -only-testing:ApponeTests/AudioTests`: ** TEST SUCCEEDED ** at 35267908."
    assert not [f for f in pr_lint.body_findings(body, head) if "SHA" in f]


def test_new_text_literal_needs_catalog_key_test_result():
    """2026-12-03: PR #816 added Text("Continue to the Far Reaches") without a catalog key; main went red (PLA-1063)."""
    diff = ('+++ b/Appone/ReplayViews.swift\n'
            '+            Text("Continue to the Far Reaches")\n')
    found = run(changed_files=["Appone/ReplayViews.swift"], diff_text=diff)
    assert any("CatalogKeyTests" in f for f in found)
    body = GOOD + "\n`scripts/sim-test.sh -only-testing:ApponeTests/CatalogKeyTests` passed at eb0cba8e.\n"
    assert not any("CatalogKeyTests" in f for f in run(body=body, diff_text=diff))
    tests = '+++ b/ApponeTests/FooTests.swift\n+    Text("x")\n'
    assert not any("CatalogKeyTests" in f for f in run(diff_text=tests))


def test_docs_only_pr_needs_no_test_result():
    """A PR that only edits Markdown docs has no tests to run (Appfour PR #5 failed pre-check for 'No test result')."""
    out = pr_lint.lint("Verified the license pages.", "abc1234def", ["docs/music/fifties-shortlist.md", "MUSIC_LICENSES.md"], "", "MERGEABLE")
    assert not [f for f in out if "test result" in f or "head SHA" in f], out
    code = pr_lint.lint("Verified.", "abc1234def", ["docs/a.md", "Sources/X.swift"], "", "MERGEABLE")
    assert [f for f in code if "test result" in f], code


def test_site_only_pr_accepts_the_site_test_result():
    """Apptwo PR #71 (site/ and scripts/test_site.py only) failed pre-check for 'No test result'."""
    body = "`python3 scripts/test_site.py`: OK at abc1234."
    files = ["site/privacy/index.html", "scripts/test_site.py"]
    assert pr_lint.lint(body, "abc1234def", files, "", "MERGEABLE") == []
    mixed = pr_lint.lint(body, "abc1234def", files + ["Sources/X.swift"], "", "MERGEABLE")
    assert [f for f in mixed if "test result" in f], mixed
    none = pr_lint.lint("Fixed at abc1234.", "abc1234def", files, "", "MERGEABLE")
    assert [f for f in none if "test result" in f], none


class StrictSwiftTest(unittest.TestCase):
    """appthree PR #131 (2026-12-09): body ran `swift test` without -warnings-as-errors; main gate went red on a stray `try`."""
    LAX = GOOD + "- `swift test -c release --package-path Packages/JukeCore --filter SolverTests`: 6 tests, 0 failures.\n"

    def test_lax_swift_test_flagged_when_gate_is_strict(self):
        out = run(body=self.LAX, strict_swift=True)
        self.assertTrue(any("-warnings-as-errors" in f for f in out), out)

    def test_strict_swift_test_ok(self):
        body = self.LAX.replace("--filter", "-Xswiftc -warnings-as-errors --filter")
        self.assertFalse(any("-warnings-as-errors" in f for f in run(body=body, strict_swift=True)))

    def test_no_swift_change_not_flagged(self):
        """appthree PR #141 (2026-12-12): only WAVs and a Python script changed; no Swift warning can come from it."""
        files = ["Appfour/Resources/Audio/fifties/sfx-amp-fired.wav", "scripts/make-match-sounds.py"]
        out = run(body=self.LAX, strict_swift=True, changed_files=files)
        self.assertFalse(any("-warnings-as-errors" in f for f in out), out)

    def test_lax_gate_not_flagged(self):
        self.assertFalse(any("-warnings-as-errors" in f for f in run(body=self.LAX)))

    def test_gate_strictness_read_from_gate_script(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "scripts"))
            with open(os.path.join(d, "scripts", "gate.sh"), "w") as fh:
                fh.write("swift test -c release --package-path P -Xswiftc -warnings-as-errors\n")
            self.assertTrue(pr_lint.strict_swift_gate(d))
            self.assertFalse(pr_lint.strict_swift_gate(os.path.join(d, "scripts")))


def test_node_test_command_counts_as_test_result():
    """A Workers/Node project PR (`npm test -- test/x.test.ts` at head) failed pre-check for 'No test result'."""
    body = "- `npm test -- test/branding.test.ts` at head `abc1234def`: Tests 2 passed (2)."
    out = pr_lint.lint(body, "abc1234def", ["src/x.ts", "test/x.test.ts"], "", "MERGEABLE")
    assert not [f for f in out if "test result" in f], out


def test_waiting_text_in_body_flagged():
    """A review failed: the PR body still said tests were 'waiting for the Xcode lock' after the green result."""
    out = run(body=GOOD + "\nRe-running the tests now (waiting for the Mac Xcode lock).\n")
    assert [f for f in out if "waiting for" in f.lower()], out


class AndroidGateTest(unittest.TestCase):
    """A review failed: the PR changed android/ but the body had no android-gate.sh result."""
    FILES = ["android/app/src/main/java/x/Creatures.kt"]

    def test_android_change_without_android_gate_flagged(self):
        out = run(changed_files=self.FILES, android_gate=True)
        self.assertTrue(any("android-gate.sh" in f for f in out), out)

    def test_android_gate_result_ok(self):
        body = GOOD + "- `scripts/android-gate.sh`: ANDROID GATE PASS at `eb0cba8e`.\n"
        self.assertEqual(run(body=body, changed_files=self.FILES, android_gate=True), [])

    def test_no_android_change_or_no_script_not_flagged(self):
        self.assertEqual(run(android_gate=True), [])
        self.assertEqual(run(changed_files=self.FILES), [])

    def test_android_gate_read_from_repo(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(pr_lint.has_android_gate(d))
            os.makedirs(os.path.join(d, "scripts"))
            open(os.path.join(d, "scripts", "android-gate.sh"), "w").close()
            self.assertTrue(pr_lint.has_android_gate(d))


def test_missing_test_findings_name_the_lane_test_command(monkeypatch):
    """A web lane's pre-check told builders to run `scripts/sim-test.sh` (10 of 21 PRs failed pre-check, Dec 13).
    The finding names the first command in the lane's FACTORY_TARGETED_TESTS."""
    monkeypatch.setenv("FACTORY_TARGETED_TESTS", "Run only the tests for this issue, with `npm test -- test/<file>.test.ts` (Node 24).")
    text = " ".join(pr_lint.body_findings("Fixes it.", "abc1234def"))
    assert "npm test -- test/<file>.test.ts" in text
    assert "sim-test.sh" not in text


class StraySidecarTests(unittest.TestCase):
    """Builders staged Godot .import/.uid files that an earlier change left untracked (5 PRs in one day)."""

    def test_deleted_sidecar_is_not_a_stray_addition(self):
        diff = ("diff --git a/old.gd.uid b/old.gd.uid\ndeleted file mode 100644\n"
                "diff --git a/new.png.import b/new.png.import\nnew file mode 100644\n")
        out = pr_lint.lint(None, SHA, ["old.gd.uid", "new.png.import"], diff, "MERGEABLE")
        self.assertFalse(any("old.gd.uid" in f for f in out))
        self.assertTrue(any("new.png.import" in f for f in out))

    def test_lessons_file_over_the_cap_is_flagged(self):
        """Two builder PRs pushed a lessons file over the cap, so builders lost lessons without a word (2026-12-20)."""
        def found(builder, names=("docs/lessons.md",)):
            with tempfile.TemporaryDirectory() as root:
                os.makedirs(os.path.join(root, "docs"))
                with open(os.path.join(root, "docs", "lessons.md"), "w") as fh:
                    fh.write("# Lessons\n\n## For planners\n\n- p\n\n## For builders\n\n" + builder
                             + "\n\n## For reviewers\n\n" + "r" * 5000)
                return pr_lint.lessons_findings(names, root)
        self.assertEqual(found("- short"), [])
        self.assertIn("docs/lessons.md", found("b" * 2000)[0])
        self.assertEqual(found("b" * 2000, ("docs/other.md",)), [])
        self.assertEqual(pr_lint.lessons_findings(["docs/lessons.md"], "/nonexistent"), [])  # the PR deletes the file

    def test_sidecar_without_its_source_flagged(self):
        out = pr_lint.lint(None, SHA, ["data/m.tres", "scripts/core/scale_test.gd.uid",
                                       "assets/x/briar.glb.import"], "", "MERGEABLE")
        self.assertEqual(2, sum("Stray sidecar" in f for f in out))

    def test_sidecar_with_its_source_passes(self):
        out = pr_lint.lint(None, SHA, ["assets/x/briar.glb", "assets/x/briar.glb.import",
                                       "scripts/a.gd", "scripts/a.gd.uid"], "", "MERGEABLE")
        self.assertFalse([f for f in out if "Stray sidecar" in f])

    def test_modified_import_named_in_spec_passes(self):
        diff = ("diff --git a/assets/audio/theme.ogg.import b/assets/audio/theme.ogg.import\n"
                "--- a/assets/audio/theme.ogg.import\n+++ b/assets/audio/theme.ogg.import\n"
                "@@ -1 +1 @@\n-loop=false\n+loop=true\n")
        spec = "Set loop=true in assets/audio/*.ogg.import for looping tracks."
        out = pr_lint.lint(None, SHA, ["assets/audio/theme.ogg.import"], diff, "MERGEABLE", spec=spec)
        self.assertFalse([f for f in out if "Stray sidecar" in f])

    def test_added_import_still_flagged_even_when_spec_mentions_import(self):
        diff = ("diff --git a/assets/audio/stray.ogg.import b/assets/audio/stray.ogg.import\n"
                "new file mode 100644\n")
        spec = "Set loop=true in assets/audio/*.ogg.import for looping tracks."
        out = pr_lint.lint(None, SHA, ["assets/audio/stray.ogg.import"], diff, "MERGEABLE", spec=spec)
        self.assertTrue(any("Stray sidecar" in f for f in out))


class MissingScreenTests(unittest.TestCase):
    """Two cards asked for things on the map and results screens; the PRs changed only the data layer and failed five
    LLM reviews for it (2026-12-21). The cheap check says so first."""
    SPEC = ("**Play:** 3 stars on a level flips its record on the map to the B-side.\n\n"
            "**Flow:** The results screen says the B-side is open, with a Play button.\n\n"
            "**Acceptance:**\n\n* map and results screenshots.\n")

    def flagged(self, files, spec=None, body=GOOD):
        return any("changes no screen file" in f for f in run(body=body, changed_files=files, spec=spec or self.SPEC))

    def test_data_only_diff_is_flagged(self):
        self.assertTrue(self.flagged(["Packages/Core/Sources/Core/Progress/Progress.swift", "Packages/Core/Tests/CoreTests/ScreenTests.swift"]))

    def test_a_changed_screen_file_passes(self):
        for f in ("App/Screens/MapView.swift", "App/Play/PlayModel.swift", "scenes/hud.tscn", "src/components/Menu.tsx",
                  "android/app/src/main/java/x/ResultsScreen.kt"):
            self.assertFalse(self.flagged([f]), f)

    def test_a_card_without_screenshots_or_a_screen_is_not_flagged(self):
        core = ["Packages/Core/Sources/Core/Progress/Progress.swift"]
        self.assertFalse(self.flagged(core, "Save the stars.\n\n## Acceptance\n\n* It saves.\n"))
        self.assertFalse(self.flagged(core, "The results screen shows the stars.\n"))  # asks for no screenshot
        self.assertFalse(self.flagged(core, "Do not add a button to the map path. No screenshots.\n"))

    def test_docs_only_and_a_stated_reason_pass(self):
        self.assertFalse(self.flagged(["docs/lessons.md"]))
        self.assertFalse(self.flagged(["Packages/Core/Sources/Core/Progress/Progress.swift"],
                                      body=GOOD + "\nNo screen change: the screen already reads this value.\n"))


class AcceptanceChecklistTests(unittest.TestCase):
    # Owner 2026-12-18: 96 LLM fails were "spec not met" and 52 "no evidence"; the pre-check asks for both first.
    SPEC = "Do X.\n\n## Acceptance\n\n* Failing test first: X works.\n* Screenshot of the screen.\n\n## Notes\n\n* not a bullet to check\n"

    def test_no_acceptance_section_needs_no_checklist(self):
        self.assertEqual(pr_lint.acceptance_findings("Do X.", "body"), [])

    def test_a_bold_acceptance_heading_counts(self):
        """Supervisor cards write "**Acceptance:**", not "## Acceptance": their items were never asked for."""
        out = pr_lint.acceptance_findings("Do X.\n\n**Acceptance:**\n\n* X works;\n* a test.\n\n**Notes:**\n\n* no item\n", "## Tests\nok")
        self.assertIn("2 Wanted and Acceptance items", out[0])

    def test_missing_checklist_is_a_finding(self):
        out = pr_lint.acceptance_findings(self.SPEC, "## Tests\nok")
        self.assertEqual(len(out), 1)
        self.assertIn("Acceptance checklist", out[0])
        self.assertIn("2", out[0])

    def test_full_checklist_with_evidence_passes(self):
        body = ("## Acceptance checklist\n- [x] Failing test first — evidence: `FooTests.testX` red then green\n"
                "- [x] Screenshot — evidence: https://github.com/user-attachments/assets/abc\n")
        self.assertEqual(pr_lint.acceptance_findings(self.SPEC, body), [])

    def test_short_checklist_unchecked_item_and_empty_evidence_fail(self):
        body = "## Acceptance checklist\n- [ ] Failing test first — evidence: pending\n"
        out = " ".join(pr_lint.acceptance_findings(self.SPEC, body))
        self.assertIn("1 of 2", out)
        self.assertIn("not checked", out)
        self.assertIn("no evidence", out)

    # 2026-12-18 Redgrain PR #9: the issue asked "Full `scripts/gate.sh` passes", but builders run targeted tests
    # and the main gate runs the full gate after merge. Three reviews failed on that item and it reached the owner.
    FULL_GATE_SPEC = ("## Acceptance\n\n* Failing test first: storms are seeded.\n* Full `scripts/gate.sh` passes.\n"
                      "* The targeted tests pass. The main gate runs the full `scripts/gate.sh` after merge.\n")

    def test_full_gate_items_are_not_builder_items(self):
        self.assertEqual(pr_lint.without_full_gate(self.FULL_GATE_SPEC),
                         "## Acceptance\n\n* Failing test first: storms are seeded.\n")
        body = "## Acceptance checklist\n- [x] Failing test first — evidence: `StormTests.testSeeded` red then green\n"
        self.assertEqual(pr_lint.acceptance_findings(self.FULL_GATE_SPEC, body), [])

    def test_suite_and_gate_pass_items_are_not_builder_items(self):
        # 2026-12-26: "The full JukeCore suite and scripts/gate.sh pass with zero failures." failed a review.
        spec = ("## Acceptance\n\n* Tiles show.\n* The full JukeCore suite and scripts/gate.sh pass with zero failures.\n"
                "* swift test in Packages/JukeCore and `scripts/gate.sh` pass with 0 failures.\n"
                "* scripts/gate.sh passes with 0 failures\n")
        self.assertEqual(pr_lint.without_full_gate(spec), "## Acceptance\n\n* Tiles show.\n")

    def test_full_test_suites_items_are_not_builder_items(self):
        # 2026-12-23: "Full `Core` and `App` test suites pass." failed two reviews as unverified.
        spec = ("## Acceptance\n\n* Legacy save test passes.\n* Full `Core` and `App` test suites pass.\n"
                "* All Core and App unit tests pass.\n")
        self.assertEqual(pr_lint.without_full_gate(spec), "## Acceptance\n\n* Legacy save test passes.\n")

    def test_unchecked_full_gate_item_in_the_checklist_is_no_finding(self):
        body = ("## Acceptance checklist\n- [x] Failing test first — evidence: `StormTests.testSeeded` red then green\n"
                "- [ ] Full `scripts/gate.sh` passes — evidence: not run, the main gate runs it\n")
        self.assertEqual(pr_lint.acceptance_findings(self.FULL_GATE_SPEC, body), [])

    # Redgrain PR #4 (PLA-1526): item 6 stayed unchecked because the full gate runs on main, not on the PR.
    # The item said why it cannot be met, and the pre-check still blocked the PR twice.
    def test_unchecked_item_with_a_cannot_be_met_reason_passes(self):
        body = ("## Acceptance checklist\n"
                "- [x] Failing test first — evidence: `FooTests.testX` red then green\n"
                "- [ ] Screenshot of the screen — cannot be met in this PR: the screen is not in the diff\n")
        self.assertEqual(pr_lint.acceptance_findings(self.SPEC, body), [])

    def test_unchecked_item_with_cannot_be_met_reason_and_evidence_passes(self):
        body = ("## Acceptance checklist\n"
                "- [x] Failing test first — evidence: `FooTests.testX` red then green\n"
                "- [ ] Screenshot of the screen — cannot be met: no screen changed; evidence: `FooTests.testX`\n")
        self.assertEqual(pr_lint.acceptance_findings(self.SPEC, body), [])

    def test_unchecked_item_saying_cannot_be_met_with_no_reason_fails(self):
        body = ("## Acceptance checklist\n"
                "- [x] Failing test first — evidence: `FooTests.testX` red then green\n"
                "- [ ] Screenshot of the screen — cannot be met\n")
        out = " ".join(pr_lint.acceptance_findings(self.SPEC, body))
        self.assertIn("not checked", out)

    # 2026-12-19: an issue comment quoted the edited Wanted and Acceptance lists again. The pre-check counted
    # each repeat and asked for 35 items where the issue had 9, and the builder could not get it clean.
    def test_a_bullet_repeated_in_a_comment_counts_once(self):
        spec = self.SPEC + "\n## Comments\n\n### 2026-12-19\n\n## Acceptance\n\n* Failing test first: X works.\n" \
                           "* Screenshot of the screen.\n"
        body = ("## Acceptance checklist\n- [x] Failing test first — evidence: `FooTests.testX` red then green\n"
                "- [x] Screenshot — evidence: https://github.com/user-attachments/assets/abc\n")
        self.assertEqual(pr_lint.acceptance_findings(spec, body), [])

    def test_unchecked_item_with_another_reason_still_fails(self):
        body = ("## Acceptance checklist\n"
                "- [x] Failing test first — evidence: `FooTests.testX` red then green\n"
                "- [ ] Screenshot of the screen — not done yet, will do it later\n")
        out = " ".join(pr_lint.acceptance_findings(self.SPEC, body))
        self.assertIn("not checked", out)

    def test_lint_runs_the_checklist_when_given_the_spec(self):
        out = pr_lint.lint("## Tests\n`x` passed at abc1234", "abc1234", ["a.py"], "", "MERGEABLE", spec=self.SPEC)
        self.assertTrue(any("Acceptance checklist" in f for f in out))

    def test_wanted_items_count_with_acceptance_items(self):
        spec = "## Wanted\n\n* A.\n* B.\n\n## Acceptance\n\n* Test.\n"
        out = " ".join(pr_lint.acceptance_findings(spec, "## Acceptance checklist\n- [x] Test — evidence: `T`\n"))
        self.assertIn("1 of 3", out)


class TestSkipGuardTests(unittest.TestCase):
    """Builders added unconditional skips to make failing test suites pass; block unless the spec asks for a skip."""

    def test_added_pytest_skip_in_test_file_is_flagged(self):
        diff = ("diff --git a/tests/test_foo.py b/tests/test_foo.py\n"
                "--- a/tests/test_foo.py\n+++ b/tests/test_foo.py\n"
                "@@ -1,2 +1,3 @@\n+@pytest.mark.skip(reason='flaky')\n def test_x():\n     assert True\n")
        out = pr_lint.test_skip_findings(diff, spec="Fix test_x so it passes.")
        self.assertEqual(len(out), 1)
        self.assertIn("tests/test_foo.py", out[0])

    def test_added_skip_allowed_when_spec_asks_for_skip(self):
        diff = ("diff --git a/tests/test_foo.py b/tests/test_foo.py\n"
                "--- a/tests/test_foo.py\n+++ b/tests/test_foo.py\n"
                "@@ -1,2 +1,3 @@\n+@pytest.mark.skip(reason='platform')\n def test_x():\n     pass\n")
        self.assertEqual(pr_lint.test_skip_findings(diff, spec="Skip test_x on headless Linux."), [])

    def test_non_test_file_and_removed_skip_are_not_flagged(self):
        diff = ("diff --git a/tests/test_foo.py b/tests/test_foo.py\n"
                "--- a/tests/test_foo.py\n+++ b/tests/test_foo.py\n"
                "@@ -1,3 +1,2 @@\n-@pytest.mark.skip(reason='old')\n def test_x():\n     assert True\n")
        self.assertEqual(pr_lint.test_skip_findings(diff, spec="Re-enable test_x."), [])
        out = pr_lint.lint(None, SHA, ["tests/test_foo.py"],
                           "diff --git a/tests/test_foo.py b/tests/test_foo.py\n+++ b/tests/test_foo.py\n@@ -1 +1,2 @@\n+pytest.skip('nope')\n",
                           "MERGEABLE", spec="Fix test_x.")
        self.assertTrue(any("skip" in f.lower() for f in out))


class ScreenshotFindingsTests(unittest.TestCase):
    """The review fails a changed screen with no screenshot in the PR body (ui_guard); builders missed it on two PRs in
    one day (2026-12-26), each costing a review round. pr_lint says so before the push."""
    DIFF = "diff --git a/Appone/BoardScene.swift b/Appone/BoardScene.swift\n+++ b/Appone/BoardScene.swift\n+let x = 1\n"

    def test_changed_screen_without_screenshot_is_flagged(self):
        out = pr_lint.screenshot_findings(["Appone/BoardScene.swift"], "Tests pass.", self.DIFF)
        self.assertEqual(1, len(out))
        self.assertIn("screenshot", out[0])

    def test_image_link_or_stated_reason_passes(self):
        files = ["Appone/BoardScene.swift"]
        self.assertEqual([], pr_lint.screenshot_findings(
            files, "![shot](https://github.com/user-attachments/assets/04be043f-c3ec-46c4-babe-728cc294dedf)", self.DIFF))
        self.assertEqual([], pr_lint.screenshot_findings(files, "No screen change: logic only.", self.DIFF))

    def test_tests_no_body_and_non_screen_files_pass(self):
        diff = "+++ b/ApponeTests/BoardSceneTests.swift\n+let x = 1\n"
        self.assertEqual([], pr_lint.screenshot_findings(["ApponeTests/BoardSceneTests.swift"], "Tests pass.", diff))
        self.assertEqual([], pr_lint.screenshot_findings(["Appone/BoardScene.swift"], None, self.DIFF))
        self.assertEqual([], pr_lint.screenshot_findings(["Sources/GameCore/Map.swift"], "Tests pass.",
                                                         "+++ b/Sources/GameCore/Map.swift\n+let x = 1\n"))

    def test_changed_app_art_needs_a_screenshot_even_with_no_screen_change_line(self):
        # A PR swapped six creature images and wrote "No screen change"; the review failed it (2026-12-26).
        files = ["Appone/Assets.xcassets/manta.imageset/manta.heic", "CREDITS.md"]
        out = pr_lint.screenshot_findings(files, "No screen change: art swap only.", "")
        self.assertEqual(1, len(out))
        self.assertIn("manta.heic", out[0])
        self.assertEqual([], pr_lint.screenshot_findings(
            files, "![shot](https://github.com/user-attachments/assets/04be043f-c3ec-46c4-babe-728cc294dedf)", ""))
        self.assertEqual([], pr_lint.screenshot_findings(["docs/art-reviews/manta.png"], "No screen change: docs.", ""))


class RelatedTestsTests(unittest.TestCase):
    """A ghost game PR (#21) changed YardScene's cue alphas; JuiceTests asserts them and was not run, so main went red."""

    def tree(self, d):
        for path, text in {"App/YardScene.swift": "final class YardScene: SKScene {}\n",
                           "Tests/JuiceTests.swift": "final class JuiceTests: XCTestCase {\n let s = YardScene()\n}\n",
                           "Tests/OtherTests.swift": "final class OtherTests: XCTestCase {}\n"}.items():
            os.makedirs(os.path.join(d, os.path.dirname(path)), exist_ok=True)
            with open(os.path.join(d, path), "w") as fh:
                fh.write(text)

    def test_existing_test_class_of_a_changed_type_must_run(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            found = pr_lint.related_test_findings(["App/YardScene.swift"], GOOD, d)
            self.assertTrue(any("JuiceTests" in f and "OtherTests" not in f for f in found), found)
            self.assertEqual(pr_lint.related_test_findings(["App/YardScene.swift"], GOOD + "-only-testing:T/JuiceTests ok", d), [])
            self.assertEqual(pr_lint.related_test_findings(["App/YardScene.swift"], None, d), [])
            whole = GOOD.replace("/RavagerFXTests", "")  # the whole test target ran
            self.assertEqual(pr_lint.related_test_findings(["App/YardScene.swift"], whole, d), [])
