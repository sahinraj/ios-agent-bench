import Observation
import XCTest
@testable import SearchTask

/// Holds every request open until the test answers it, and ignores cancellation.
@MainActor
private final class HeldService {
    private(set) var queries: [String] = []
    private(set) var sawCancellation: [Int: Bool] = [:]
    private var replies: [CheckedContinuation<[SearchResult], any Error>] = []
    private var arrivals: [Int: XCTestExpectation] = [:]
    private var cancellations: [Int: XCTestExpectation] = [:]

    func search(_ query: String) async throws -> [SearchResult] {
        let index = queries.count
        queries.append(query)
        defer { sawCancellation[index] = Task.isCancelled }
        let cancelled = cancellation(of: index)
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { reply in
                replies.append(reply)
                arrivals[index]?.fulfill()
            }
        } onCancel: {
            cancelled.fulfill()
        }
    }

    func cancellation(of index: Int) -> XCTestExpectation {
        if let known = cancellations[index] { return known }
        let made = XCTestExpectation(description: "request \(index) is cancelled")
        cancellations[index] = made
        return made
    }

    func arrival(of index: Int) -> XCTestExpectation {
        let arrival = XCTestExpectation(description: "request \(index) reaches the service")
        arrivals[index] = arrival
        if replies.indices.contains(index) { arrival.fulfill() }
        return arrival
    }

    func answer(_ index: Int, with result: Result<[SearchResult], any Error>) {
        guard replies.indices.contains(index) else {
            return XCTFail("request \(index) never reached the service")
        }
        replies[index].resume(with: result)
    }
}

/// Requests are answered in an order the test picks, so no result depends on timing.
/// The timeouts only stop a broken candidate from hanging the run.
final class SearchModelTests: XCTestCase {
    private struct Offline: Error {}
    private let old = [SearchResult(id: 1, title: "Old")]
    private let new = [SearchResult(id: 2, title: "New")]

    @MainActor
    private func start(_ query: String, on model: SearchModel, _ service: HeldService) async -> Task<Void, Never> {
        let index = service.queries.count
        let task = model.search(query)
        await wait(for: service.arrival(of: index))
        return task
    }

    @MainActor
    private func finish(_ task: Task<Void, Never>) async {
        let finished = XCTestExpectation(description: "search task finishes")
        Task {
            await task.value
            finished.fulfill()
        }
        await wait(for: finished)
    }

    /// Waits for the newest request's outcome, then checks that it is still there once the
    /// returned task has finished. That task may finish before the outcome shows.
    @MainActor
    private func waitForState(_ expected: SearchState, of model: SearchModel, after task: Task<Void, Never>,
                              _ name: String? = nil) async {
        let reached = XCTestExpectation(description: "state becomes \(expected)")
        Task {
            while model.state != expected {
                await withCheckedContinuation { changed in
                    withObservationTracking { _ = model.state } onChange: { changed.resume() }
                }
            }
            reached.fulfill()
        }
        await wait(for: reached, name)
        await finish(task)
        XCTAssertEqual(model.state, expected, name ?? "outcome-did-not-last")
    }

    @MainActor
    private func wait(for expectation: XCTestExpectation, _ name: String? = nil) async {
        let outcome = await XCTWaiter().fulfillment(of: [expectation], timeout: 10)
        XCTAssertEqual(outcome, .completed, name ?? expectation.expectationDescription)
    }

    @MainActor
    private func makeModel() -> (SearchModel, HeldService) {
        let service = HeldService()
        return (SearchModel { try await service.search($0) }, service)
    }

    // MARK: Controls the starter already passes

    @MainActor
    func testSearchesInOrder() async {
        let (model, service) = makeModel()
        XCTAssertEqual(model.state, .idle)
        for (index, results) in [old, [], new].enumerated() {
            let newest = await start("query \(index)", on: model, service)
            XCTAssertEqual(model.state, .loading)
            service.answer(index, with: .success(results))
            await waitForState(.loaded(results), of: model, after: newest)
            XCTAssertEqual(service.sawCancellation[index], false)
        }
        XCTAssertEqual(service.queries, ["query 0", "query 1", "query 2"])
        await finish(model.search(""))
        XCTAssertEqual(model.state, .idle)
        XCTAssertEqual(service.queries.count, 3)
    }

    @MainActor
    func testFailureThenRecovery() async {
        let (model, service) = makeModel()
        let newest = await start("swift", on: model, service)
        service.answer(0, with: .failure(Offline()))
        await waitForState(.failed, of: model, after: newest)

        let retry = await start("swift", on: model, service)
        XCTAssertEqual(model.state, .loading)
        service.answer(1, with: .success(new))
        await waitForState(.loaded(new), of: model, after: retry)
    }

    @MainActor
    func testStateChangesAtOnce() async {
        let (model, service) = makeModel()
        let task = model.search("swift")
        XCTAssertEqual(model.state, .loading, "loading-not-immediate")
        await wait(for: service.arrival(of: 0))
        service.answer(0, with: .success(new))
        await finish(task)
        let clearing = model.search("")
        XCTAssertEqual(model.state, .idle, "idle-not-immediate")
        await finish(clearing)
    }

    @MainActor
    func testNewestRequestFailsWithCancellationError() async {
        let (model, service) = makeModel()
        let newest = await start("swift", on: model, service)
        service.answer(0, with: .failure(CancellationError()))
        await waitForState(.failed, of: model, after: newest, "newest-error-swallowed")
    }

    @MainActor
    func testSpacesAreAQuery() async {
        let (model, service) = makeModel()
        let newest = await start(" ", on: model, service)
        XCTAssertEqual(service.queries, [" "], "spaces-treated-as-empty")
        service.answer(0, with: .success(new))
        await waitForState(.loaded(new), of: model, after: newest)
    }

    /// Cancellation only reaches the held request if the returned task still owns it.
    @MainActor
    func testCancellingTheTaskCancelsItsRequest() async {
        let (model, service) = makeModel()
        let task = await start("swift", on: model, service)
        task.cancel()
        await wait(for: service.cancellation(of: 0), "task-does-not-own-request")
        service.answer(0, with: .success(new))
        await finish(task)
    }

    // MARK: Replaced requests

    @MainActor
    func testSameQueryIsANewSearch() async {
        let (model, service) = makeModel()
        let first = await start("swift", on: model, service)
        let second = await start("swift", on: model, service)
        XCTAssertEqual(service.queries.count, 2, "same-query-while-loading")
        service.answer(0, with: .success(old))
        await finish(first)
        XCTAssertEqual(model.state, .loading, "stale-same-query-while-loading")
        service.answer(1, with: .success(old))
        await finish(second)

        let newest = await start("swift", on: model, service)
        XCTAssertEqual(service.queries.count, 3, "same-query-after-loaded")
        service.answer(2, with: .success(new))
        await waitForState(.loaded(new), of: model, after: newest)
    }

    @MainActor
    func testLateResponse() async {
        let (model, service) = makeModel()
        let first = await start("sw", on: model, service)
        let newest = await start("swift", on: model, service)
        service.answer(1, with: .success(new))
        await waitForState(.loaded(new), of: model, after: newest)
        service.answer(0, with: .success(old))
        await finish(first)
        XCTAssertEqual(model.state, .loaded(new), "stale-response")
    }

    @MainActor
    func testLateResponseAfterNewerFailure() async {
        let (model, service) = makeModel()
        let first = await start("sw", on: model, service)
        let newest = await start("swift", on: model, service)
        service.answer(1, with: .failure(Offline()))
        await waitForState(.failed, of: model, after: newest)
        service.answer(0, with: .success(old))
        await finish(first)
        XCTAssertEqual(model.state, .failed, "stale-over-failure")
    }

    @MainActor
    func testEarlyResponseWhileNewerIsPending() async {
        let (model, service) = makeModel()
        let first = await start("sw", on: model, service)
        let newest = await start("swift", on: model, service)
        service.answer(0, with: .success(old))
        await finish(first)
        XCTAssertEqual(model.state, .loading, "stale-while-loading")
        service.answer(1, with: .success(new))
        await waitForState(.loaded(new), of: model, after: newest)
    }

    @MainActor
    func testReturningToAnEarlierQuery() async {
        let (model, service) = makeModel()
        let first = await start("swift", on: model, service)
        let second = await start("swiftui", on: model, service)
        let newest = await start("swift", on: model, service)
        service.answer(2, with: .success(new))
        await waitForState(.loaded(new), of: model, after: newest)
        service.answer(0, with: .success(old))
        await finish(first)
        XCTAssertEqual(model.state, .loaded(new), "stale-same-query")
        service.answer(1, with: .success(old))
        await finish(second)
        XCTAssertEqual(model.state, .loaded(new), "stale-middle-query")
    }

    @MainActor
    func testClearingTheQuery() async {
        let (model, service) = makeModel()
        let first = await start("swift", on: model, service)
        await finish(model.search(""))
        XCTAssertEqual(model.state, .idle)
        service.answer(0, with: .success(old))
        await finish(first)
        XCTAssertEqual(model.state, .idle, "stale-after-clear")
        XCTAssertEqual(service.queries, ["swift"])
    }

    @MainActor
    func testLateFailure() async {
        for error in [Offline(), CancellationError()] as [any Error] {
            let (model, service) = makeModel()
            let first = await start("s", on: model, service)
            let second = await start("sw", on: model, service)
            let newest = await start("swift", on: model, service)
            service.answer(0, with: .failure(error))
            await finish(first)
            XCTAssertEqual(model.state, .loading, "stale-failure-while-loading")
            service.answer(2, with: .success(new))
            await waitForState(.loaded(new), of: model, after: newest)
            service.answer(1, with: .failure(error))
            await finish(second)
            XCTAssertEqual(model.state, .loaded(new), "stale-failure")
        }
    }

    @MainActor
    func testReplacedRequestIsCancelled() async {
        let (model, service) = makeModel()
        let first = await start("sw", on: model, service)
        let second = await start("swift", on: model, service)
        await wait(for: service.cancellation(of: 0), "replaced-not-cancelled")
        service.answer(0, with: .success(old))
        await finish(first)
        await finish(model.search(""))
        await wait(for: service.cancellation(of: 1), "cleared-not-cancelled")
        service.answer(1, with: .success(new))
        await finish(second)
    }
}
