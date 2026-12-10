func timeOfImpact(center: SIMD2<Double>, velocity: SIMD2<Double>, radius: Double, a: SIMD2<Double>, b: SIMD2<Double>) -> Double? {
  func dist(_ p: SIMD2<Double>) -> Double { let ab = b - a; let l = (ab * ab).sum(); let t = l == 0 ? 0 : max(0, min(1, ((p - a) * ab).sum() / l)); let d = p - (a + t * ab); return (d * d).sum().squareRoot() }
  if dist(center) <= radius + 1e-12 { return 0 }
  var lo = 0.0, hi = 1.0; let n = 4000
  var hit: Double? = nil
  for i in 1...n { let t = Double(i) / Double(n); if dist(center + t * velocity) <= radius { hit = t; lo = Double(i - 1) / Double(n); hi = t; break } }
  guard hit != nil else { return nil }
  for _ in 0..<80 { let m = (lo + hi) / 2; if dist(center + m * velocity) <= radius { hi = m } else { lo = m } }
  return hi
}
