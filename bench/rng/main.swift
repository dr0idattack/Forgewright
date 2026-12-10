var ok = 0
func check(_ c: Bool, _ n: String) { if c { ok += 1 } else { print("FAIL \(n)") } }
struct RefRNG { var s: UInt64; mutating func next() -> UInt64 { s &+= 0x9E3779B97F4A7C15; var z = s; z = (z ^ (z >> 30)) &* 0xBF58476D1CE4E5B9; z = (z ^ (z >> 27)) &* 0x94D049BB133111EB; return z ^ (z >> 31) } }
func refShuffle<T>(_ a: [T], seed: UInt64) -> [T] { var a = a; var r = RefRNG(s: seed); if a.count > 1 { for i in stride(from: a.count - 1, through: 1, by: -1) { let j = Int(r.next() % UInt64(i + 1)); a.swapAt(i, j) } }; return a }
func refPick(_ w: [Double], _ r: inout RefRNG) -> Int { let t = w.reduce(0, +); let x = Double(r.next() >> 11) * 0x1p-53 * t; var c = 0.0; for (i, v) in w.enumerated() { c += v; if x < c && v > 0 { return i } }; return w.lastIndex(where: { $0 > 0 })! }
var a = SplitMix64(seed: 42); var b = RefRNG(s: 42)
check((0..<1000).allSatisfy { _ in a.next() == b.next() }, "next() stream")
var g = SplitMix64(seed: 7); let x = Int.random(in: 0..<1_000_000, using: &g)
check(x >= 0 && x < 1_000_000, "RandomNumberGenerator conformance")
check(shuffled(Array(0..<50), seed: 2026) == refShuffle(Array(0..<50), seed: 2026) && shuffled([Int](), seed: 1).isEmpty && shuffled([9], seed: 1) == [9], "shuffle matches reference")
let w = [0.0, 3.0, 0.0, 1.0, 6.0]
var m = SplitMix64(seed: 99); var n = RefRNG(s: 99)
check((0..<5000).allSatisfy { _ in weightedPick(w, rng: &m) == refPick(w, &n) }, "weighted pick matches")
var q = SplitMix64(seed: 5); var counts = [0, 0, 0, 0, 0]
for _ in 0..<20000 { counts[weightedPick(w, rng: &q)] += 1 }
check(counts[0] == 0 && counts[2] == 0 && abs(Double(counts[4]) / 20000 - 0.6) < 0.02, "zero weights never, ratios right")
print("SCORE \(ok)/5")
