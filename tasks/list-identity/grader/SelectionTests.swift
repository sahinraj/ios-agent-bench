import XCTest
@testable import Calibration

final class SelectionTests: XCTestCase {
    private let original = [Row(id: 8, title: "A"), Row(id: 3, title: "A")]

    func testReorder() {
        var selection = Selection()
        selection.replace(original)
        selection.select(at: 1)
        XCTAssertEqual(selection.selectedID, 3)
        selection.replace([Row(id: 3, title: "Renamed"), original[0]])
        XCTAssertEqual(selection.selectedID, 3, "identity-regression")
    }

    func testDeletionAndReinsertion() {
        var selection = Selection()
        selection.replace(original)
        selection.select(at: 0)
        selection.replace([original[1]])
        XCTAssertNil(selection.selectedID)
        selection.replace(original)
        XCTAssertNil(selection.selectedID)
    }

    func testInsertAndInvalidIndices() {
        var selection = Selection()
        selection.replace(original)
        selection.select(at: 0)
        selection.replace([Row(id: 4, title: "B")] + original)
        XCTAssertEqual(selection.selectedID, 8)
        for index in [-1, 3] {
            selection.select(at: 1)
            selection.select(at: index)
            XCTAssertNil(selection.selectedID)
        }
    }
}
