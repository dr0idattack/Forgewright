# Model bench

Four Swift tasks with hidden checks: `lru` (O(1) LRU cache), `rng` (SplitMix64, seeded shuffle, weighted pick), `actor` (Swift 6 request coalescer), `toi` (circle vs capsule time of impact). Each `reference.swift` scores 5/5.

Run: `bench/run.sh <opencode model> <task>`, for example `bench/run.sh linuxbox/linuxbox-model lru`. Each run appends to `~/.cyrus/factory/bench.jsonl`, which the status page shows under "Test runs".
