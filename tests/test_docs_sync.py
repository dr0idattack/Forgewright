import hashlib
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = os.path.join(ROOT, "README.md")
HOW = os.path.join(ROOT, "docs", "how-it-works.md")
SETUP = os.path.join(ROOT, "docs", "setup.md")
LOOPS = os.path.join(ROOT, "docs", "loops.html")
BENCH_README = os.path.join(ROOT, "bench", "README.md")
PDF = os.path.join(ROOT, "docs", "Forgewright-blueprint.pdf")
BLUEPRINT_SHA = os.path.join(ROOT, "docs", ".blueprint-sha")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def compute_blueprint_sha():
    """Combined SHA-256 hash of docs/how-it-works.md and docs/setup.md."""
    h = hashlib.sha256()
    for path in (HOW, SETUP):
        h.update(os.path.basename(path).encode("utf-8"))
        h.update(b"\0")
        with open(path, "rb") as f:
            h.update(f.read())
        h.update(b"\0")
    return h.hexdigest()


class DocsStaleClaimsTests(unittest.TestCase):
    FORBIDDEN = (
        "The default is Claude",
        "fresh Claude",
        "The Linear and Cyrus path (Mac)",
        "Claude 4, Codex 1, Antigravity 1",
        "issue or feedback in Linear",
        "wakes a fresh Claude",
        "stalling the Mac",
    )

    def test_no_stale_claims_in_active_docs(self):
        for path in (README, HOW, SETUP, LOOPS):
            text = _read(path)
            rel = os.path.relpath(path, ROOT)
            for phrase in self.FORBIDDEN:
                self.assertNotIn(phrase, text, f"stale claim {phrase!r} found in {rel}")

    def test_loops_html_reflects_current_architecture(self):
        text = _read(LOOPS)
        for required in (
            "GitHub Issues or Linear",
            "fresh head-model session fixes it",
            "github/supervise_gh.py",
            "mac/supervise.py",
            "vendor_caps",
            "lane_concurrency",
            "Antigravity 2, Claude 2, Codex 1, OpenCode 2",
            "review.py --review-job",
        ):
            self.assertIn(required, text, f"missing from docs/loops.html: {required}")

    def test_loops_html_decouples_backend_from_host(self):
        text = _read(LOOPS)
        self.assertNotIn("A Mac host runs this with launchd; a Linux host runs the same code with systemd.", text)
        self.assertIn("backend", text.lower())
        self.assertIn("host", text.lower())

    def test_bench_readme_is_generic_and_notes_active_home(self):
        text = _read(BENCH_README)
        self.assertIn("<provider>/<model>", text)
        self.assertIn("active factory home", text.lower())


class BlueprintSyncTests(unittest.TestCase):
    def test_blueprint_pdf_matches_source_docs_sha(self):
        self.assertTrue(os.path.exists(PDF), "docs/Forgewright-blueprint.pdf is missing")
        self.assertTrue(
            os.path.exists(BLUEPRINT_SHA),
            "docs/.blueprint-sha is missing; regenerate docs/Forgewright-blueprint.pdf and record the hash",
        )
        recorded = _read(BLUEPRINT_SHA).strip().split()[0]
        actual = compute_blueprint_sha()
        self.assertEqual(
            recorded,
            actual,
            "docs/how-it-works.md or docs/setup.md changed without regenerating docs/Forgewright-blueprint.pdf "
            "and updating docs/.blueprint-sha",
        )


if __name__ == "__main__":
    unittest.main()
