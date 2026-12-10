"""Run each classifier tier over router_eval.json and print accuracy. Real calls: Haiku CLI and linuxbox."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import review

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "router_eval.json")


def tier_label(name, title, desc):
    if name == "keywords":
        return review.keyword_label(title, desc)
    ask = review.ask_haiku if name == "haiku" else review.ask_linuxbox
    return review.parse_label(ask(title, desc))


def main():
    rows = json.load(open(DATA))
    for name in sys.argv[1:] or ["haiku", "linuxbox", "keywords"]:
        kind_ok = diff_ok = both = n = 0
        misses, t0 = [], time.time()
        for r in rows:
            try:
                got = tier_label(name, r["title"], r["description"])
            except Exception as e:
                if n == 0 and name != "keywords":
                    print(f"{name}: down ({str(e)[:80]})")
                    break
                got = None
            n += 1
            if got is None:
                misses.append((r["title"][:50], "invalid", r["kind"]))
                continue
            k, d = got["kind"] == r["kind"], got["difficulty"] == r["difficulty"]
            kind_ok, diff_ok, both = kind_ok + k, diff_ok + d, both + (k and d)
            if not k:
                misses.append((r["title"][:50], got["kind"], r["kind"]))
        else:
            print(f"{name}: kind {kind_ok}/{n}  difficulty {diff_ok}/{n}  both {both}/{n}  ({(time.time() - t0) / n:.1f} s/call)")
            for t, g, w in misses:
                print(f"   kind miss: {t!r} got {g} want {w}")


if __name__ == "__main__":
    main()
