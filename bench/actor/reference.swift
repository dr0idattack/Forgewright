actor Coalescer<Key: Hashable & Sendable, Value: Sendable> {
  let fetch: @Sendable (Key) async throws -> Value; var tasks: [Key: Task<Value, Error>] = [:]
  init(fetch: @escaping @Sendable (Key) async throws -> Value) { self.fetch = fetch }
  func value(for key: Key) async throws -> Value {
    if let t = tasks[key] { return try await t.value }
    let f = fetch; let t = Task { try await f(key) }; tasks[key] = t
    defer { tasks[key] = nil }
    return try await t.value
  }
}
