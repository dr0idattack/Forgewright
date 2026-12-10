import Foundation
var ok = 0
func check(_ c: Bool, _ n: String) { if c { ok += 1 } else { print("FAIL \(n)") } }
let c = LRUCache<String, Int>(capacity: 2)
c.set(1, for: "a"); c.set(2, for: "b"); _ = c.value(for: "a"); c.set(3, for: "c")
check(c.value(for: "b") == nil && c.count == 2, "evicts least recent")
check(c.keysByRecency == ["c", "a"], "recency order")
c.set(10, for: "a")
check(c.count == 2 && c.value(for: "a") == 10 && c.keysByRecency.first == "a", "update keeps size, moves to front")
let z = LRUCache<Int, Int>(capacity: 0); z.set(1, for: 1)
check(z.count == 0 && z.value(for: 1) == nil, "capacity 0")
let big = LRUCache<Int, Int>(capacity: 20_000)
let t0 = Date()
for i in 0..<400_000 { big.set(i, for: i % 30_000); _ = big.value(for: (i * 7) % 30_000) }
let dt = Date().timeIntervalSince(t0)
check(dt < 1.5 && big.count == 20_000, "O(1) speed (\(String(format: "%.2f", dt))s)")
print("SCORE \(ok)/5")
