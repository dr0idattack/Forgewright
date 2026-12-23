import os
import re
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = os.path.join(ROOT, "README.md")
HOW = os.path.join(ROOT, "docs", "how-it-works.md")
SETUP = os.path.join(ROOT, "docs", "setup.md")
PDF = os.path.join(ROOT, "docs", "Forgewright-blueprint.pdf")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class DocsDecouplingAndHeadTests(unittest.TestCase):
    def test_how_it_works_decouples_backend_from_host(self):
        text = _read(HOW)
        self.assertNotIn("**Mac** (Linear backend)", text)
        self.assertNotIn("**Linux computer** (GitHub backend)", text)
        self.assertIn("**GitHub backend**", text)
        self.assertIn("**Linear backend**", text)
        self.assertIn("`backend`", text)
        self.assertIn("`host`", text)

    def test_setup_decouples_backend_from_host(self):
        text = _read(SETUP)
        self.assertNotIn("## The Linear and Cyrus path (Mac)", text)
        self.assertNotIn("GitHub Issues, a Linux computer and `systemd`", text)
        self.assertIn("## The Linear and Cyrus backend", text)
        self.assertRegex(text, r"(?i)linux.*macOS|macOS.*linux")

    def test_head_model_is_model_agnostic_in_readme_and_how_it_works(self):
        for path in (README, HOW):
            text = _read(path)
            self.assertNotIn("The default is Claude", text, path)
            for token in (
                "FACTORY_HEAD",
                "claude",
                "antigravity[:model]",
                "codex[:model]",
                "opencode:<model>",
                "cmd:<command>",
            ):
                self.assertIn(token, text, f"{token} missing in {os.path.basename(path)}")

    def test_readme_layout_decouples_backend_from_host(self):
        text = _read(README)
        self.assertNotIn("The live copy on Linux (GitHub projects)", text)
        self.assertNotIn("The live copy on the Mac (Linear projects)", text)


class BlueprintPdfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.path.exists(PDF):
            cls.pdf_bytes = b""
            cls.pdf_text = ""
            return
        with open(PDF, "rb") as f:
            cls.pdf_bytes = f.read()
        pdftotext = shutil.which("pdftotext")
        if not pdftotext:
            raise unittest.SkipTest("pdftotext is not installed; cannot verify PDF text")
        r = subprocess.run([pdftotext, PDF, "-"], capture_output=True, text=True, check=True)
        cls.pdf_text = r.stdout

    def test_pdf_is_valid_and_non_empty(self):
        self.assertTrue(self.pdf_bytes.startswith(b"%PDF-"))
        self.assertGreater(len(self.pdf_bytes), 50_000)

    def test_pdf_contains_updated_sections(self):
        text = self.pdf_text
        for required in (
            "GitHub backend",
            "Linear backend",
            "The Linear and Cyrus backend",
            "FACTORY_HEAD",
            "routing.py",
            "lanes.py",
            "prompts.py",
            "demoapp.toml.example",
            "cmd:<command>",
            "lane_concurrency",
            "auto_route",
        ):
            self.assertIn(required, text, f"missing from PDF text: {required}")

    def test_pdf_has_no_stale_or_private_strings(self):
        text = self.pdf_text
        for forbidden in (
            "The Linear and Cyrus path (Mac)",
            "Linux computer (GitHub backend)",
            "Mac (Linear backend)",
            "The default is Claude",
            "/home/",
            "/Users/",
        ):
            self.assertNotIn(forbidden, text, f"forbidden string in PDF text: {forbidden}")

    def test_pdf_rendered_mermaid_diagrams(self):
        text = self.pdf_text
        # Raw Mermaid source directives must not leak into the rendered PDF.
        self.assertNotIn("%%{init:", text)
        self.assertNotIn("flowchart LR", text)
        self.assertNotIn("flowchart TD", text)
        # Diagram node labels should still be present in the rendered SVG/text output.
        for label in (
            "New issue",
            "Is the lock free?",
            "The builder opens a PR",
            "Supervisor timer",
        ):
            self.assertIn(label, text, f"diagram label missing from PDF: {label}")


if __name__ == "__main__":
    unittest.main()
