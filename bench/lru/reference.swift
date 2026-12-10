final class LRUCache<Key: Hashable, Value> {
  final class Node { let key: Key; var value: Value; var prev: Node?; var next: Node?; init(_ k: Key, _ v: Value) { key = k; value = v } }
  let capacity: Int; var map: [Key: Node] = [:]; var head: Node?; var tail: Node?
  init(capacity: Int) { self.capacity = capacity }
  var count: Int { map.count }
  var keysByRecency: [Key] { var o: [Key] = []; var n = head; while let c = n { o.append(c.key); n = c.next }; return o }
  private func unlink(_ n: Node) { n.prev?.next = n.next; n.next?.prev = n.prev; if head === n { head = n.next }; if tail === n { tail = n.prev }; n.prev = nil; n.next = nil }
  private func push(_ n: Node) { n.next = head; head?.prev = n; head = n; if tail == nil { tail = n } }
  func value(for key: Key) -> Value? { guard let n = map[key] else { return nil }; unlink(n); push(n); return n.value }
  func set(_ value: Value, for key: Key) {
    guard capacity > 0 else { return }
    if let n = map[key] { n.value = value; unlink(n); push(n); return }
    let n = Node(key, value); map[key] = n; push(n)
    if map.count > capacity, let t = tail { unlink(t); map[t.key] = nil }
  }
}
