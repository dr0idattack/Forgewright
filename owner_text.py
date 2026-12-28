"""Short text for people on GitHub: long comments fold, and a request to the owner says what to look at and how to answer
(owner 2026-12-28). Pure functions; nothing is lost, agents still read the folded part."""
import re

ASK_MARK = "<!-- owner-ask -->"  # answers of the owner count from the newest comment with this mark
SHORT = 400
OPEN_POINT = re.compile(r"^- \*\*(?:blocker|major)\*\* (?:`[^`]*` )?(.*)$", re.M)
IMAGE = re.compile(r"\.(?:png|jpe?g|gif|webp)$", re.I)
SOUND = re.compile(r"\.(?:wav|ogg|mp3|m4a|caf)$", re.I)
VIDEO = re.compile(r"https://[^\s()\[\]<>]+\.(?:gif|mp4)\b", re.I)


def details(text, title="Details"):
    return f"<details><summary>{title}</summary>\n\n{text.strip()}\n\n</details>"


def cut(text, limit):
    """The first sentences that fit in limit; else the words that fit."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    end = max(text.rfind(p, 0, limit) for p in (". ", "? ", "! "))
    return text[:end + 1] if end > 0 else text[:limit].rsplit(" ", 1)[0] + " …"


def fold(body, limit=SHORT):
    """A long comment: its first paragraph, and its last when that is a plain short sentence; the rest is folded."""
    body = (body or "").strip()
    if len(body) <= limit or "<details>" in body:
        return body
    first, _, rest = body.partition("\n\n")
    if "```" in first:
        return details(body)
    if len(first) > 300:
        return f"{cut(first, 300)}\n\n{details(body)}"
    rest, last = rest.strip(), ""
    if "\n\n" in rest:
        head, _, tail = rest.rpartition("\n\n")
        if len(tail) <= 300 and "```" not in tail and head.count("```") % 2 == 0 and not re.match(r"[-#*>|`<\d]", tail):
            rest, last = head, tail
    return "\n\n".join(x for x in (first, last, details(rest) if rest else "") if x)


def in_short(report, fallback):
    """The builder's `In short:` line, else the card title."""
    m = re.search(r"^[\s*#>-]*In short:?[\s*]*(\S.*)$", report or "", re.M | re.I)
    return cut(m.group(1) if m else fallback, 300)


def pr_body(closes, issue_line, short, checks, summary, commits):
    """A PR body: one short summary, the check count, pictures and video; all the rest folded for the reviewer."""
    at = re.search(r"^## (?:Images in this PR|Playtest video)", checks, re.M)
    tests, media = (checks[:at.start()].strip(), checks[at.start():].strip()) if at else (checks.strip(), "")
    passed, failed = (len(re.findall(rf"^\*\*{w}\*\*", tests, re.M)) for w in ("PASS", "FAIL"))
    count = f"**Checks:** {passed} passed, {failed} failed" if passed or failed else ""
    more = "\n\n".join(x for x in (issue_line, tests, f"## Summary\n\n{summary}", f"## Commits\n\n{commits}") if x)
    return "\n\n".join(x for x in (closes.strip(), f"**In short:** {short}", count, media,
                                   details(more, "Details for the reviewer")) if x)


def ask(repo, sha, reason, review="", files=(), body="", risky=()):
    """The comment that asks the owner for a decision: why, what to look at, what is still open, how to answer."""
    raw = f"https://github.com/{repo}/raw/{sha}/"
    name = lambda f: f.rsplit("/", 1)[-1]
    pics = [f for f in files if IMAGE.search(f) and f.startswith("docs/")]
    sounds = [f for f in files if SOUND.search(f)]
    video = VIDEO.search(body or "")
    look = []
    if pics:
        look.append("Look at the pictures:\n\n" + "\n".join(f"   ![{name(f)}]({raw}{f})" for f in pics[:4])
                    + (f"\n\n   ({len(pics) - 4} more in the PR)" if len(pics) > 4 else ""))
    if sounds:
        look.append("Listen: " + " · ".join(f"[{name(f)}]({raw}{f})" for f in sounds[:8])
                    + (f" ({len(sounds) - 8} more in the PR)" if len(sounds) > 8 else ""))
    if video:
        look.append(f"Watch the game: [short video]({video.group(0)})")
    if risky:
        look.append("Read these files: " + " · ".join(f"[{name(f)}](https://github.com/{repo}/blob/{sha}/{f})" for f in risky[:5]))
    if not look:
        look.append("This PR has no picture, sound or video. Decide from the reason above.")
    points = [cut(re.split(r"(?<=[.!?])\s", p)[0], 140) for p in OPEN_POINT.findall(review or "")][:3]
    why = cut((reason or "").split("**Adversarial review")[0], 300)
    out = [ASK_MARK, "## Your decision is needed", f"**Why:** {why}",
           "**How to review:**\n\n" + "\n".join(f"{n}. {x}" for n, x in enumerate(look, 1))]
    if points:
        out.append("**Reviewer still objects:**\n\n" + "\n".join(f"- {p}" for p in points))
    out.append("**How to answer:** write one comment here.\n\n- `merge`: take it as it is.\n"
               "- Any other words: say what to change. Claude changes it.\n- To drop the work, close the PR.\n\n"
               "You do not have to read the code.")
    return "\n\n".join(out)
