struct Counter {
    let limit: Int
    private(set) var value = 0

    mutating func add(_ amount: Int) {
        value += amount
    }
}
// broken on purpose
