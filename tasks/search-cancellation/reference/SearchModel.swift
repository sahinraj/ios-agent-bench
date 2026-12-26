import Observation

struct SearchResult: Equatable, Sendable {
    let id: Int
    let title: String
}

enum SearchState: Equatable, Sendable {
    case idle
    case loading
    case loaded([SearchResult])
    case failed
}

@MainActor
@Observable
final class SearchModel {
    typealias Service = @Sendable (String) async throws -> [SearchResult]

    private(set) var state = SearchState.idle
    private let service: Service
    @ObservationIgnored private var current: Task<Void, Never>?
    @ObservationIgnored private var newest = 0

    init(service: @escaping Service) {
        self.service = service
    }

    @discardableResult
    func search(_ query: String) -> Task<Void, Never> {
        current?.cancel()
        current = nil
        newest += 1
        guard !query.isEmpty else {
            state = .idle
            return Task {}
        }
        state = .loading
        let number = newest
        let task = Task {
            let outcome: SearchState
            do {
                outcome = .loaded(try await service(query))
            } catch {
                outcome = .failed
            }
            guard number == newest else { return }
            state = outcome
        }
        current = task
        return task
    }
}
