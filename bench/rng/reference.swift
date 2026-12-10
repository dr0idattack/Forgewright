struct SplitMix64: RandomNumberGenerator { var s: UInt64; init(seed: UInt64) { s = seed }
  mutating func next() -> UInt64 { s &+= 0x9E3779B97F4A7C15; var z = s; z = (z ^ (z >> 30)) &* 0xBF58476D1CE4E5B9; z = (z ^ (z >> 27)) &* 0x94D049BB133111EB; return z ^ (z >> 31) } }
func shuffled<T>(_ a: [T], seed: UInt64) -> [T] { var a = a; var r = SplitMix64(seed: seed); if a.count > 1 { for i in stride(from: a.count - 1, through: 1, by: -1) { a.swapAt(i, Int(r.next() % UInt64(i + 1))) } }; return a }
func weightedPick(_ w: [Double], rng: inout SplitMix64) -> Int { let t = w.reduce(0, +); let x = Double(rng.next() >> 11) * 0x1p-53 * t; var c = 0.0; for (i, v) in w.enumerated() { c += v; if v > 0 && x < c { return i } }; return w.lastIndex { $0 > 0 }! }
