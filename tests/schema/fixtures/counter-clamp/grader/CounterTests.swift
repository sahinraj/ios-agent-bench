import Testing
@testable import Counter

@Suite struct CounterTests {
    @Test func staysInRange() {
        var counter = Counter(limit: 3)
        counter.add(5)
        #expect(counter.value == 3)
        counter.add(-9)
        #expect(counter.value == 0)
    }

    @Test func labelsTheValue() {
        #expect(Counter(limit: 3).label == "0 of 3")
    }
}
