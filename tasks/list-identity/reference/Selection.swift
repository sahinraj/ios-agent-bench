struct Row {
    let id: Int
    let title: String
}

struct Selection {
    private var rows: [Row] = []
    private var position: Int?

    var selectedID: Int? {
        guard let position, rows.indices.contains(position) else { return nil }
        return rows[position].id
    }

    mutating func replace(_ rows: [Row]) {
        self.rows = rows
    }

    mutating func select(at index: Int) {
        position = rows.indices.contains(index) ? index : nil
    }
}
