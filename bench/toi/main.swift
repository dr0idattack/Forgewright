var ok = 0
func near(_ a: Double?, _ b: Double?) -> Bool { if let a, let b { return abs(a - b) < 1e-6 }; return a == nil && b == nil }
func check(_ c: Bool, _ n: String) { if c { ok += 1 } else { print("FAIL \(n)") } }
let s0 = SIMD2<Double>(-5, 0), s1 = SIMD2<Double>(5, 0)
check(near(timeOfImpact(center: [0, 5], velocity: [0, -10], radius: 1, a: s0, b: s1), 0.4), "face hit")
check(near(timeOfImpact(center: [10, 5], velocity: [0, -10], radius: 1, a: s0, b: s1), nil) && near(timeOfImpact(center: [0, 5], velocity: [10, 0], radius: 1, a: s0, b: s1), nil) && near(timeOfImpact(center: [0, 5], velocity: [0, -3], radius: 1, a: s0, b: s1), nil), "misses")
check(near(timeOfImpact(center: [6, 5], velocity: [0, -10], radius: 1.5, a: s0, b: s1), (5 - (1.25).squareRoot()) / 10), "end cap")
check(near(timeOfImpact(center: [0, 0.5], velocity: [3, 3], radius: 1, a: s0, b: s1), 0), "already touching")
check(near(timeOfImpact(center: [0, 10], velocity: [10, -10], radius: 1, a: [0, 0], b: [10, 10]), (10 - 2.0.squareRoot()) / 20), "diagonal")
print("SCORE \(ok)/5")
