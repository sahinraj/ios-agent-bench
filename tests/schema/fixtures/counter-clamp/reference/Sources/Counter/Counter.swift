struct Counter {
    let limit: Int
    private(set) var value = 0

    mutating func add(_ amount: Int) {
        value = min(max(value + amount, 0), limit)
    }
}
