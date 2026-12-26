struct Row {
    let id: Int
    let title: String
}

struct Selection {
    private var rows: [Row] = []
    private(set) var selectedID: Int?

    mutating func replace(_ rows: [Row]) {
        self.rows = rows
        if let selectedID, !rows.contains(where: { $0.id == selectedID }) {
            self.selectedID = nil
        }
    }

    mutating func select(at index: Int) {
        selectedID = rows.indices.contains(index) ? rows[index].id : nil
    }
}
