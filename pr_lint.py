#!/usr/bin/env python3
"""Cheap deterministic PR pre-check. Builders run it before they push; the factory runs it before the LLM review.

    python3 pr_lint.py                      lint the current branch against origin/main (no PR body checks)
    python3 pr_lint.py --pr N --repo R      also lint the PR body (read with `gh pr view`)
    python3 pr_lint.py --report FILE        also lint a report that will become the PR body

Exit 1 when there are findings. Stdlib only; Pillow is optional (opaque-corner check)."""
import argparse
import glob
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run from a worktree: localcfg sits next to this file
import localcfg  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

# "pending" before a noun ("a pending `play()` call") is code talk, not a result; before a check word it is a result.
CLAIM = re.compile(r"\bpending\b(?!\s+(?!(?:review|results?|runs?|checks?|tests?|ci|gate|approval|merge|acceptance)\b)[`\w])"
                   r"|\b(todo|tbd|waiting for)\b|(?<=:)\s*(still )?running\b", re.I)
SHA = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b", re.I)
GATE = re.compile(r"gate\.sh|gradlew|gradle|swift test|xcodebuild|sim-test\.sh|npm (run )?test|vitest", re.I)
ATTRIBUTION = re.compile(r"co-authored-by|generated with|\U0001F916", re.I)
SCRATCH = re.compile(r"(^|/)(output_art|tmp|\.factory|\.(?:bench|baseline|worktree|tmp|godot)[^/]*|DerivedData|pr-evidence)/|^/tmp/|\.log$", re.I)
MAX_SCRATCH_FINDINGS = 10
XCODEPROJ = re.compile(r"\.xcodeproj/")
TRACKED_XCODEPROJ = localcfg.APP + ".xcodeproj/"  # the one project the repos track
CONTACT = re.compile(r"(contact|sheet)[^/]*\.(png|jpe?g|heic)$", re.I)
EVIDENCE = re.compile(r"(^|/)(docs|screenshots|marketing|store)/", re.I)
CREATURE_ART = re.compile(r"\.png$", re.I)
CREATURE_PATH = re.compile(r"(pose|creature|idle|sprite)", re.I)
# UV texture maps of a 3D model are opaque by design: no cut-out check
TEXTURE_MAP = re.compile(r"(^|/)models/|_(base_?color|albedo|diffuse|emissive|emission|normal|roughness|metal(lic)?|orm|ao|height)\.png$", re.I)
MARKER = re.compile(r"^\+(<{7}|>{7})(\s|$)")
TEST_CLASS = re.compile(r"^\s*(?:@\w+\s+)*(?:final\s+)?class\s+(\w+)")
NEW_TEST = re.compile(r"^\+\s*func\s+(test\w*)\(")
WHOLE_TARGET = re.compile(r"-only-testing:\w+(?![\w/])")
SWIFT_TEST = re.compile(r"swift test[^`\n]*")
FAILED_RUN = re.compile(r"\b[1-9]\d* (failures?|failed)\b|\bTEST FAILED\b|:\s*failed\b", re.I)


def has_alpha(data):
    """PNG color type 4 or 6, or a tRNS chunk."""
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 26:
        return True  # not a PNG we can read: do not flag
    if data[25] in (4, 6):
        return True
    pos = 8
    while pos + 8 <= len(data):
        n = int.from_bytes(data[pos:pos + 4], "big")
        if data[pos + 4:pos + 8] == b"tRNS":
            return True
        pos += 12 + n
    return False


def corners_opaque(data):
    """All four corner pixels fully opaque. Skipped (False) without Pillow."""
    if Image is None:
        return False
    import io
    try:
        im = Image.open(io.BytesIO(data)).convert("RGBA")
    except Exception:
        return False
    w, h = im.size
    return all(im.getpixel(p)[3] == 255 for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)))


def test_command():
    """The lane's targeted test command: the first `command` in FACTORY_TARGETED_TESTS, else the iOS one."""
    m = re.search(r"`([^`]+)`", os.environ.get("FACTORY_TARGETED_TESTS", ""))
    return m.group(1) if m else "scripts/sim-test.sh -only-testing:<Target>/<Class>"


def body_findings(body, head_sha, docs_only=False, site_only=False):
    out = []
    cmd = test_command()
    word = CLAIM.search(body)
    if word:
        out.append(f"PR body says '{word.group(0).strip()}'. Replace it with the real result.")
    if "file:///" in body:
        out.append("PR body has a file:/// link. Upload the file with `gh pr comment <N> --attach <path>` and show it in the PR body.")
    shas = [s.lower() for s in SHA.findall(body)]
    shas += re.findall(rf"\b{head_sha[:7].lower()}[0-9a-f]{{0,33}}\b", body.lower())  # an all-digit short head SHA (no hex letter)
    if not shas:
        if not docs_only:
            out.append(f"No head SHA in PR body. Write the test result as `{cmd}` ... at <head sha>.")
    elif not any(head_sha.lower().startswith(s) for s in shas):
        out.append(f"Stale PR body: no SHA matches head {head_sha[:8]}. Update the checks to the current head.")
    for line in body.splitlines():  # a merged PR with "at <head>: failed, 1 failure" broke main
        if FAILED_RUN.search(line) and any(head_sha.lower().startswith(s) for s in SHA.findall(line.lower())):
            # The failure belongs to the commit right after it ("3 failures at abc1234"), else to the last one before it,
            # else to the first one after it: a report may tell of an old failure and name the head later in the line.
            hit = FAILED_RUN.search(line)
            close = re.match(rf"[^.;]{{0,12}}\b(?:at|on)\s+`?({SHA.pattern})", line[hit.end():], re.I)
            named = [(m.start(), m.group(0)) for m in SHA.finditer(line)]
            sha = close.group(1) if close else ([s for n, s in named if n < hit.start()][-1:] or [named[0][1]])[0]
            if not head_sha.lower().startswith(sha.lower()):
                continue
            out.append(f"A test fails at the head: {line.strip()[:120]}. Fix it; a failing test turns main red.")
            break
    tested = GATE.search(body) or (site_only and "python3 scripts/test_site.py" in body)
    if not tested and not docs_only:
        out.append(f"No test result in PR body. Run the targeted tests (`{cmd}`) and write the result.")
    if ATTRIBUTION.search(body):
        out.append("Agent attribution in PR body (Co-authored-by, Generated with, robot emoji). Remove it.")
    return out


def new_app_text_literal(diff_text):
    """True when the diff adds a Text("...") literal to an app file (CatalogKeyTests needs a catalog key)."""
    path = ""
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("+") and path.startswith(localcfg.APP + "/") and 'Text("' in line:
            return True
    return False


def new_test_classes(diff_text, sources):
    """XCTest classes that get a new `func test...`. sources: {changed Swift test file path: its text at the head}.
    The class comes from the file, not the diff: a hunk header often shows `import XCTest`, not the class."""
    out, path = [], ""
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        m = NEW_TEST.match(line)
        if not m or path not in sources:
            continue
        cls = None
        for src in sources[path].splitlines():
            c = TEST_CLASS.search(src)
            cls = c.group(1) if c else cls
            if re.search(rf"\bfunc\s+{m.group(1)}\(", src):
                break
        else:
            cls = None
        if cls and cls not in out:
            out.append(cls)
    return out


def read_sources(names, root="."):
    """{path: text} for the changed Swift test files (for new_test_classes)."""
    out = {}
    for n in names:
        p = os.path.join(root, n)
        if n.endswith(".swift") and "Tests/" in n and os.path.isfile(p):
            with open(p, encoding="utf-8", errors="replace") as fh:
                out[n] = fh.read()
    return out


def strict_swift_gate(root="."):
    """True when the repo's scripts/gate.sh runs `swift test` with -warnings-as-errors."""
    try:
        with open(os.path.join(root, "scripts", "gate.sh"), encoding="utf-8", errors="replace") as fh:
            return any("-warnings-as-errors" in m for m in SWIFT_TEST.findall(fh.read()))
    except OSError:
        return False


def has_android_gate(root="."):
    """True when the repo has scripts/android-gate.sh."""
    return os.path.isfile(os.path.join(root, "scripts", "android-gate.sh"))


LESSONS_MAX = 2000  # the planner and builder sections together; review.project_lessons drops lines over this


def lessons_findings(names, root="."):
    """A changed lessons.md whose planner and builder sections pass the cap: agents would lose lessons (2026-12-20)."""
    out = []
    for n in names:
        p = os.path.join(root, n)
        if os.path.basename(n) != "lessons.md" or not os.path.isfile(p):
            continue
        with open(p, encoding="utf-8", errors="replace") as fh:
            parts = re.split(r"(?m)^## ", fh.read())[1:]
        size = len("\n".join("## " + x.strip() for x in parts if re.search("planner|builder", x.split("\n", 1)[0], re.I)))
        if size > LESSONS_MAX:
            out.append(f"{n}: the planner and builder sections have {size} characters, over the {LESSONS_MAX} cap, so agents "
                       "lose lessons. Merge or shorten lines.")
    return out


SWIFT_TYPE = re.compile(r"^\s*(?:@\w+\s+)*(?:(?:public|internal|private|fileprivate|final|open)\s+)*(?:class|struct|enum|actor)\s+(\w+)", re.M)
XCTEST_CLASS = re.compile(r"^\s*(?:@\w+\s+)*(?:final\s+)?class\s+(\w+)\s*:\s*XCTestCase", re.M)


def related_test_findings(names, body, root="."):
    """Existing XCTest classes that name a type declared in a changed app file must run too: a ghost game PR (#21)
    changed YardScene's cue alphas, ran only its own tests, and JuiceTests turned main red (2026-12-28)."""
    if body is None or WHOLE_TARGET.search(body):
        return []
    types = set()
    for n in names:
        p = os.path.join(root, n)
        if n.endswith(".swift") and not TEST_FILE.search(n) and os.path.isfile(p):
            with open(p, encoding="utf-8", errors="replace") as fh:
                types |= set(SWIFT_TYPE.findall(fh.read()))
    if not types:
        return []
    word = re.compile(r"\b(?:" + "|".join(sorted(types)) + r")\b")
    missing = []
    for path in sorted(glob.glob(os.path.join(root, "**", "*.swift"), recursive=True)):
        if not TEST_FILE.search(os.path.relpath(path, root)):
            continue
        with open(path, encoding="utf-8", errors="replace") as fh:
            src = fh.read()
        if word.search(src):
            missing += [c for c in XCTEST_CLASS.findall(src) if not re.search(rf"\b{c}\b", body) and c not in missing]
    if not missing:
        return []
    more = f" and {len(missing) - 8} more" if len(missing) > 8 else ""
    return [f"Existing test classes use a type you changed but the PR body names no run of them: {', '.join(missing[:8])}{more}. "
            "Run them with `-only-testing:<Target>/<Class>` and write the result (an untested old test turns main red)."]


# "## Acceptance" or a bold "**Acceptance:**" line (supervisor cards); the section ends at the next heading of either kind.
SPEC_ACCEPTANCE = re.compile(r"^(?:#+\s*|\*\*)(?:Acceptance|Wanted)\b[^\n]*\n(.*?)(?=^#+\s|^\*\*[^*\n]+\*\*|\Z)", re.S | re.M | re.I)
CHECKLIST = re.compile(r"^#+\s*Acceptance checklist[^\n]*\n(.*?)(?=^#+\s|\Z)", re.S | re.M | re.I)
BULLET = re.compile(r"^[*-]\s+\S", re.M)  # top-level only: a nested bullet is detail, not an item
CHECK_ITEM = re.compile(r"^\s*[*-]\s*\[([ xX])\]\s*(.*)$", re.M)
NO_EVIDENCE = re.compile(r"^(none|n/?a|todo|tbd|pending|-|\?)?\W*$", re.I)


# "Full `Core` and `App` test suites pass" and "All Core and App unit tests pass" ask for the full gate too (2026-12-23).
FULL_GATE = re.compile(r"full\s+`?(?:scripts/)?gate\.sh|full gate|main gate runs"
                       r"|\bfull\b[^.\n]{0,40}\bsuites?\b|\ball\b[^.\n]{0,40}\bunit tests pass"
                       r"|gate\.sh`?\s+pass", re.I)
# An unchecked item that says why it cannot be met, with words after the phrase, does not block the PR
# (Redgrain PR #4, PLA-1526: item 6 said the full gate runs on main, and the pre-check blocked it twice).
# The LLM review still judges whether the reason holds. A bare "cannot be met" with no reason still fails.
CANNOT_BE_MET = re.compile(r"\bcan(?:not|'t| not) be (?:met|satisfied)\b[^\w]*(\w.*)$", re.I)


def without_full_gate(spec):
    """Drop spec bullets that ask for the full gate: builders run targeted tests, and the main gate runs the
    full gate after merge (2026-12-18 Redgrain PR #9 failed three reviews on such an item)."""
    return "".join(line for line in (spec or "").splitlines(keepends=True)
                   if not (BULLET.match(line) and FULL_GATE.search(line)))


def acceptance_findings(spec, body):
    """The PR body's `## Acceptance checklist` answers each `## Acceptance` bullet of the issue with evidence
    (owner 2026-12-18: 96 LLM review fails were "spec not met", 52 "no evidence"; a cheap check asks first)."""
    # Count each bullet once: an issue comment can quote the Wanted and Acceptance lists again (2026-12-19).
    need = len({line.strip() for m in SPEC_ACCEPTANCE.findall(without_full_gate(spec))
                for line in m.splitlines() if BULLET.match(line)})
    if not need:
        return []
    fix = (f"Add `## Acceptance checklist` to the PR body: one `- [x] <item> — evidence: <test name, file, or link>` "
           f"line for each of the issue's {need} Wanted and Acceptance items.")
    c = CHECKLIST.search(body or "")
    items = [i for i in (CHECK_ITEM.findall(c.group(1)) if c else []) if not FULL_GATE.search(i[1])]
    if not items:
        return [f"No Acceptance checklist in PR body. {fix}"]
    out = []
    if len(items) < need:
        out.append(f"Acceptance checklist has {len(items)} of {need} items. {fix}")
    for n, (mark, text) in enumerate(items, 1):
        ev = re.search(r"evidence:\s*(.*)$", text, re.I)
        if mark == " " and CANNOT_BE_MET.search(text):
            continue  # the printed reason stands in for the check and its evidence; the LLM review judges it
        if mark == " ":
            out.append(f"Acceptance checklist item {n} is not checked. Meet it, or say in the item why it cannot be met.")
        if not ev or NO_EVIDENCE.match(ev.group(1).strip()):
            out.append(f"Acceptance checklist item {n} has no evidence. Name the test, file, or link that shows it.")
    return out


# A card that wants something on a screen and asks for a screenshot of it needs a changed screen file (2026-12-21: two
# PRs changed only the data layer and failed five LLM reviews). Replayed on 139 merged PRs: no false finding.
SCREEN_PLACE = (r"(?:results? screen|title screen|play screen|level screen|settings(?: screen)?|on the map|map path|sidebar"
                r"|hud|button|overlay|panel)")
SCREEN_VERB = r"(?:shows?|says?|displays?|opens?|appears?|sits?|flips?|draws?|adds?|taps?|tapping|plays?)"
ASKS_FOR_SCREEN = re.compile(rf"\b{SCREEN_VERB}\b[^.;\n]{{0,90}}\b{SCREEN_PLACE}s?\b"
                             rf"|\b{SCREEN_PLACE}s?\b[^.;\n]{{0,70}}\b{SCREEN_VERB}\b", re.I)
SCREENSHOT = re.compile(r"\bscreen ?shots?\b", re.I)
NOT_ASKED = re.compile(r"\b(?:no|not|without|never|unchanged|out of scope|don't|keep|already|now|today|currently|bug|find)\b", re.I)
SCREEN_FILE = re.compile(r"(?:^|/)(?:screens?|views?|app|play|ui|hud|scenes?|components?|pages?|game|battlefield|skirmish)/[^/]+"
                         r"\.(?:swift|kt|gd|tscn|tsx|jsx|vue|svelte|css|html)$"
                         r"|(?:view|screen|scene|panel|hud|sidebar|card|button)\w*\.(?:swift|kt|gd|tscn|tsx|jsx)$", re.I)
TEST_FILE = re.compile(r"(?:^|/)(?:\w*tests?|specs?)/|tests?\.\w+$", re.I)
NO_SCREEN_CHANGE = re.compile(r"\bno screen changes?:\s*\w", re.I)
FACTORY_TEXT = re.compile(r"^(?:## (?:For (?:builders|planners|reviewers)|Comments)|Lessons from |Factory rules: )", re.M)  # added to .factory/ISSUE.md


def screen_findings(spec, body, changed_files):
    if not changed_files or all(f.lower().endswith(".md") for f in changed_files) or NO_SCREEN_CHANGE.search(body or ""):
        return []
    if any(SCREEN_FILE.search(f) and not TEST_FILE.search(f) for f in changed_files):
        return []
    lines = [x.strip(" *-") for x in re.split(r"(?<=[.;])\s+|\n", FACTORY_TEXT.split(spec or "")[0])]
    lines = [x for x in lines if not NOT_ASKED.search(x)]
    asked = [x for x in lines if ASKS_FOR_SCREEN.search(x)]
    if not asked or not any(SCREENSHOT.search(x) for x in lines):
        return []
    return [f"The issue asks for something on a screen (\"{asked[0][:140]}\"), but the diff changes no screen file. Build that "
            "part too. If the screen needs no change, write `No screen change: <reason>` in the PR body."]


# The review fails a changed screen with no screenshot in the PR body (review.ui_guard); builders missed it on two PRs
# in one day (2026-12-26). The same rule here lets the builder fix it before the push.
UI_FILE = re.compile("^" + re.escape(localcfg.APP) + r"/(?!.*Tests/).*(View|Screen|Strip|Panel|Layout|Scene|Overlay|Card)\w*\.swift$")
IMAGE_URL = re.compile(r"https://[^\s)\"'<>]+?(?:\.(?:png|jpe?g|gif)\b|/user-attachments/assets/[0-9a-f-]+)")


# Changed app art is a screen change: "No screen change" does not excuse it (a creature art swap failed review, 2026-12-26).
APP_ART = re.compile("^" + re.escape(localcfg.APP) + r"/.*\.(?:heic|png|jpe?g|webp)$", re.I)


def screenshot_findings(changed_files, body, diff_text):
    if body is None or IMAGE_URL.search(body):
        return []
    art = [f for f in changed_files if APP_ART.search(f)]
    if art:
        return [f"The diff changes app art ({art[0]}), so players see a change. Attach a screenshot of it from the "
                "iPhone 17 Pro test simulator; `No screen change` does not cover art."]
    if NO_SCREEN_CHANGE.search(body):
        return []
    ui = {f for f in changed_files if UI_FILE.search(f)}
    path = ""
    for line in (diff_text or "").splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("+") and path in ui:
            return [f"The diff changes a screen ({path}), but the PR body has no screenshot. Attach a screenshot of each "
                    "changed screen from the iPhone 17 Pro test simulator, or write `No screen change: <reason>`."]
    return []


TEST_PATH = re.compile(r"(?:^|/)(?:test_[^/]+\.py|[^/]+_test\.(?:py|gd)|[^/]+Tests?\.swift|[^/]+Tests?\.kt)$")
TEST_SKIP = re.compile(r"@pytest\.mark\.skip\b|pytest\.skip\(|@unittest\.skip\b|\bXCTSkip\(")
SPEC_ASKS_SKIP = re.compile(r"\b(?:skip\s+(?:the\s+|this\s+)?test\w*|xfail|disable\s+test\w*)\b", re.I)


def test_skip_findings(diff_text, spec=None):
    """Block added unconditional test skips in test files unless the spec explicitly asks to skip tests."""
    if spec and SPEC_ASKS_SKIP.search(spec):
        return []
    path, flagged = "", []
    for line in (diff_text or "").splitlines():
        if line.startswith("+++ "):
            path = "" if line[4:] == "/dev/null" else line[4:].removeprefix("b/")
        elif line.startswith("+") and not line.startswith("+++") and TEST_PATH.search(path) and TEST_SKIP.search(line):
            if path not in flagged:
                flagged.append(path)
    return [f"Added unconditional test skip in {p}. Fix the failing test instead of skipping it." for p in flagged]


def lint(body, head_sha, changed_files, diff_text, mergeable, image_paths=None, sources=None, strict_swift=False,
         android_gate=False, spec=None):
    """Short finding strings. body None means no PR yet: body checks are skipped."""
    docs_only = bool(changed_files) and all(f.lower().endswith(".md") for f in changed_files)  # no tests to run
    site_only = bool(changed_files) and all(f.startswith("site/") or f == "scripts/test_site.py" for f in changed_files)
    out = [] if body is None else body_findings(body, head_sha, docs_only, site_only)
    if body is not None and spec:
        out += acceptance_findings(spec, body) + screen_findings(spec, body, changed_files)
    scratch = [f for f in changed_files
               if SCRATCH.search(f) or (XCODEPROJ.search(f) and not f.startswith(TRACKED_XCODEPROJ))
               or (CONTACT.search(f) and not EVIDENCE.search(f))]
    for f in scratch[:MAX_SCRATCH_FINDINGS]:
        out.append(f"Scratch file in diff: {f}. Remove it from the branch.")
    if len(scratch) > MAX_SCRATCH_FINDINGS:
        out.append(f"Scratch files in diff: ... and {len(scratch) - MAX_SCRATCH_FINDINGS} more scratch files. Remove them from the branch.")
    changed = set(changed_files)
    deleted = set(re.findall(r"^diff --git a/(.+) b/\1\ndeleted file mode ", diff_text, re.MULTILINE))
    added = set(re.findall(r"^diff --git a/(.+) b/\1\nnew file mode ", diff_text, re.MULTILINE))
    spec_wants_import = bool(spec and re.search(r"\.import\b", spec))
    for f in changed_files:  # Godot sidecar whose source is not in the diff: another change left it untracked
        if f.endswith((".import", ".uid")) and f not in deleted and f.rsplit(".", 1)[0] not in changed:
            if f.endswith(".import") and f not in added and spec_wants_import:
                continue
            out.append(f"Stray sidecar in diff: {f} (its source is not in this change). Restore this path from the merge base before committing.")
    if mergeable == "CONFLICTING" or any(MARKER.match(l) for l in diff_text.splitlines()):
        out.append("Merge conflict with main (or conflict markers in the diff). Merge origin/main and fix it.")
    out += test_skip_findings(diff_text, spec)
    if body is not None and "CatalogKeyTests" not in body and new_app_text_literal(diff_text):
        out.append(f"New Text(\"...\") literal in {localcfg.APP}/. Add its key to Localizable.xcstrings, run "
                   f"`scripts/sim-test.sh -only-testing:{localcfg.APP}Tests/CatalogKeyTests` and write the result.")
    if body is not None and not WHOLE_TARGET.search(body):
        for cls in new_test_classes(diff_text, sources or {}):
            if not re.search(rf"\b{cls}\b", body):
                out.append(f"New test in class {cls}, but the PR body names no run of {cls}. A file name is not a class: "
                           f"run `-only-testing:<Target>/{cls}` (GameCore: `--filter {cls}`) and write the result.")
    if body is not None and strict_swift and any(f.endswith(".swift") for f in changed_files) and any("-warnings-as-errors" not in m for m in SWIFT_TEST.findall(body)):
        out.append("A `swift test` run in the PR body has no `-Xswiftc -warnings-as-errors`, but scripts/gate.sh uses it. "
                   "Run the tests again with it (a warning fails main) and write that result.")
    if body is not None and android_gate and any(f.startswith("android/") for f in changed_files) \
            and "android-gate.sh" not in body:
        out.append("The diff changes android/, but the PR body has no `scripts/android-gate.sh` result. Run it and write its result line.")
    for path, data in (image_paths or {}).items():
        if EVIDENCE.search(path) or TEXTURE_MAP.search(path) or not CREATURE_ART.search(path) or not CREATURE_PATH.search(path):
            continue
        if not has_alpha(data):
            out.append(f"{path} has no alpha channel. Cut the background to transparent alpha.")
        elif corners_opaque(data):
            out.append(f"{path} has an opaque border (all 4 corners opaque). Cut the background to transparent alpha.")
    return out


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True)


def collect_local():
    """(head sha, changed files, diff text, mergeable, {added png path: bytes}, test sources) for HEAD against origin/main."""
    sha = git("rev-parse", "HEAD").stdout.strip()
    files = git("diff", "--name-only", "origin/main...HEAD").stdout.split()
    diff = git("diff", "origin/main...HEAD").stdout
    merge = git("merge-tree", "--write-tree", "origin/main", "HEAD")
    mergeable = "CONFLICTING" if merge.returncode == 1 else "MERGEABLE"
    images = {}
    for f in files:
        if f.lower().endswith(".png") and os.path.isfile(f):
            with open(f, "rb") as fh:
                images[f] = fh.read()
    return sha, files, diff, mergeable, images, read_sources(files)


def pr_body(number, repo):
    r = subprocess.run(["gh", "pr", "view", str(number), "--repo", repo, "--json", "body", "-q", ".body"],
                       capture_output=True, text=True)
    return r.stdout


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pr")
    ap.add_argument("--repo")
    ap.add_argument("--report", help="a file with the text that will become the PR body")
    args = ap.parse_args(argv)
    sha, files, diff, mergeable, images, sources = collect_local()
    body = pr_body(args.pr, args.repo) if args.pr and args.repo else None
    if args.report:
        with open(args.report, encoding="utf-8", errors="replace") as fh:
            body = fh.read()
    if body is None:  # a clean run without the body looked like a full pass, and the pre-check then failed the body
        print("The PR body was not checked. Run again with `--pr <N> --repo <owner/repo>`, or `--report <file>` before the PR exists.")
    spec = ""
    if os.path.isfile(os.path.join(".factory", "ISSUE.md")):
        with open(os.path.join(".factory", "ISSUE.md"), encoding="utf-8", errors="replace") as fh:
            spec = fh.read()
    findings = lint(body, sha, files, diff, mergeable, images, sources, strict_swift_gate(), has_android_gate(), spec)
    findings += lessons_findings(files) + screenshot_findings(files, body, diff) + related_test_findings(files, body)
    import scanners  # the same free scanners the review runs, so the builder fixes their findings first (2026-12-15)
    found = scanners.scan(".", [f for f in files if os.path.isfile(f)], diff)
    findings += found["block"]
    for f in findings:
        print(f"- {f}")
    if found["warn"]:
        print("Scanner notes on your changed lines. Fix each real one; say in the PR body why you keep any other:")
        for w in found["warn"][:40]:
            print(f"  - {w}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
