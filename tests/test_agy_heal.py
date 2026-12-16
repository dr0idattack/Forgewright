"""A hung side-lane job is stopped with all its children, so no orphan keeps its issue live (PLA-1419 class)."""
import signal
import unittest

import review

TREE = "/Users/x/.cyrus/agy-worktrees/PLA-7"
LSOF = f"p100\ncagy\nn{TREE}\np200\nchead\nn{TREE}\np300\ncclaude\nn/Users/x/.cyrus/worktrees/PLA-8\n"


class StopJob(unittest.TestCase):
    def test_kills_the_group_and_every_process_in_the_tree(self):
        groups, killed = [], []
        review.stop_job(100, TREE, lsof_text=LSOF, killpg=lambda p, s: groups.append((p, s)),
                        kill=lambda p, s: killed.append((p, s)))
        self.assertEqual(groups, [(100, signal.SIGTERM)])
        self.assertIn((200, signal.SIGTERM), killed, "an orphan child with cwd in the tree is stopped")
        self.assertNotIn(300, [p for p, _ in killed], "other issues' processes are left alone")

    def test_orphan_no_longer_keeps_the_issue_live(self):
        alive = {100, 200, 300}
        review.stop_job(100, TREE, lsof_text=LSOF, killpg=lambda p, s: alive.discard(p),
                        kill=lambda p, s: alive.discard(p))
        left = "".join(block for block in ("p" + b for b in LSOF.split("p")[1:]) if int(block[1:4]) in alive)
        self.assertNotIn("PLA-7", review.live_sessions("", 0, lsof_text=left))


if __name__ == "__main__":
    unittest.main()
