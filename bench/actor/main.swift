import Foundation
var ok = 0
@MainActor func check(_ c: Bool, _ n: String) { if c { ok += 1 } else { print("FAIL \(n)") } }
actor Counter { var n = 0; var failFirst = true; func bump() -> Int { n += 1; return n }
  func shouldFail() -> Bool { defer { failFirst = false }; return failFirst } }
struct Boom: Error {}
let counter = Counter()
let co = Coalescer<String, String> { key in
  _ = await counter.bump()
  try await Task.sleep(nanoseconds: 80_000_000)
  if key == "x", await counter.shouldFail() { throw Boom() }
  return key.uppercased()
}
let results = await withTaskGroup(of: String.self) { g in
  for i in 0..<15 { g.addTask { (try? await co.value(for: i < 10 ? "a" : "b")) ?? "err" } }
  var out: [String] = []; for await r in g { out.append(r) }; return out
}
check(results.filter { $0 == "A" }.count == 10 && results.filter { $0 == "B" }.count == 5, "values")
let n1 = await counter.n
check(n1 == 2, "one fetch per key in flight (got \(n1))")
_ = try? await co.value(for: "a")
let n2 = await counter.n
check(n2 == 3, "no caching after completion (got \(n2))")
let errs = await withTaskGroup(of: Bool.self) { g in
  for _ in 0..<4 { g.addTask { do { _ = try await co.value(for: "x"); return false } catch { return true } } }
  var out: [Bool] = []; for await r in g { out.append(r) }; return out
}
let n3 = await counter.n
check(errs.allSatisfy { $0 } && n3 == 4, "error reaches all waiters, one fetch (got \(n3))")
let again = try? await co.value(for: "x")
check(again == "X", "retry after error")
print("SCORE \(ok)/5")
