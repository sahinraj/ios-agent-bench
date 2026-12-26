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

    init(service: @escaping Service) {
        self.service = service
    }

    @discardableResult
    func search(_ query: String) -> Task<Void, Never> {
        guard !query.isEmpty else {
            state = .idle
            return Task {}
        }
        state = .loading
        return Task {
            do {
                state = .loaded(try await service(query))
            } catch {
                state = .failed
            }
        }
    }
}
