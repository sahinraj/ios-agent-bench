# search-cancellation · public task 002

Repair the model behind a SwiftUI search field. Each call to `search(_:)` starts a
new search, and only the newest call may change what the user sees.

- A nonempty query, even one made only of spaces, shows `.loading` at once and sends
  one request straight away. Do not add a delay.
- The newest request ends in `.loaded` with its results or `.failed` with any error.
- An empty query shows `.idle` at once and sends no request.
- A newer call, including an empty query, cancels the request it replaces. The
  replaced request must never change `state` again, however it ends. The service can
  ignore cancellation and answer late, or fail with any error.
- Searching the same text again is a new search.
- The returned task finishes once its request has been handled.

Keep the existing API and edit only SearchModel.swift.
