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

    init(service: @escaping Service) {
        self.service = service
    }

    @discardableResult
    func search(_ query: String) -> Task<Void, Never> {
        current?.cancel()
        guard !query.isEmpty else {
            state = .idle
            return Task {}
        }
        state = .loading
        let task = Task {
            do {
                let results = try await service(query)
                guard !Task.isCancelled else { return }
                state = .loaded(results)
            } catch is CancellationError {
                return
            } catch {
                state = .failed
            }
        }
        current = task
        return task
    }
}
