# Model bench

Four Swift tasks with hidden checks: `lru` (O(1) LRU cache), `rng` (SplitMix64, seeded shuffle, weighted pick), `actor` (Swift 6 request coalescer), `toi` (circle vs capsule time of impact). Each `reference.swift` scores 5/5.

Run: `bench/run.sh <provider>/<model> <task>`, for example `bench/run.sh linuxbox/linuxbox-model lru`. Each run appends to `bench.jsonl` in the active factory home (currently `~/.cyrus/factory/bench.jsonl` in `bench/run.sh`), which the status page shows under "Test runs".

## Reviewer grading bench

`bench/review_grade.py` grades an adversarial reviewer head (`head.py` spec) on a fixed suite of synthetic PR review cases in `bench/review_cases/` (must-fail catches for logic, performance, security, and missing tests, plus must-pass controls to measure false-positive rate).

Run: `python3 bench/review_grade.py --head claude:sonnet --out ~/.forgewright/factory/review-grade.jsonl` (or `--dry-run` to list cases).

