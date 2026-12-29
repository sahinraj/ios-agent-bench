/* Interactive controls for iOS Agent Bench GitHub Pages site.
   Zero external dependencies. All examples are synthetic repository data. */

(function () {
  'use strict';

  /* ---------- Theme toggle ---------- */
  const themeBtn = document.getElementById('theme-toggle');
  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      const current = document.documentElement.getAttribute('data-theme');
      const next = current === 'light' ? 'dark' : 'light';
      document.documentElement.setAttribute('data-theme', next);
      try { localStorage.setItem('iab-theme', next); } catch (e) {}
      const meta = document.querySelector('meta[name="theme-color"]');
      if (meta) meta.setAttribute('content', next === 'light' ? '#f6f7f9' : '#0b0f17');
    });
  }

  /* ---------- Mobile menu ---------- */
  const menuBtn = document.getElementById('menu-toggle');
  const navLinks = document.getElementById('nav-links');
  if (menuBtn && navLinks) {
    menuBtn.addEventListener('click', () => {
      const open = navLinks.classList.toggle('open');
      menuBtn.setAttribute('aria-expanded', String(open));
    });
    navLinks.querySelectorAll('a').forEach((link) => {
      link.addEventListener('click', () => {
        navLinks.classList.remove('open');
        menuBtn.setAttribute('aria-expanded', 'false');
      });
    });
  }

  /* ---------- Copy buttons ---------- */
  function flashCopied(btn) {
    const prev = btn.textContent;
    btn.textContent = 'Copied';
    btn.classList.add('copied');
    window.setTimeout(() => {
      btn.textContent = prev;
      btn.classList.remove('copied');
    }, 1500);
  }

  function copyText(text, btn) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => flashCopied(btn)).catch(() => fallbackCopy(text, btn));
    } else {
      fallbackCopy(text, btn);
    }
  }

  function fallbackCopy(text, btn) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); flashCopied(btn); } catch (e) {}
    document.body.removeChild(ta);
  }

  document.querySelectorAll('[data-copy]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const el = document.getElementById(btn.getAttribute('data-copy'));
      if (!el) return;
      const cleaned = el.innerText.replace(/^\$\s?/gm, '');
      copyText(cleaned, btn);
    });
  });

  /* ---------- Hero Calibration Stepper ---------- */
  const calibrationStages = {
    red: {
      caption: 'Starter compiles cleanly, then fails the expected identity assertion.',
      badge: 'RED CONFIRMED',
      badgeClass: 'fail',
      lines: [
        { cls: 'log-cmd', text: '$ cp tasks/list-identity/starter/Selection.swift Sources/Calibration/' },
        { cls: 'log-cmd', text: '$ swift test' },
        { cls: 'log-muted', text: "Test Case '-[CalibrationTests.SelectionTests testReorder]' started." },
        { cls: 'log-red', text: 'XCTAssertEqual failed: ("Optional(8)") is not equal to ("Optional(3)") - identity-regression' },
        { cls: 'log-red', text: 'RED: observed the expected selection regression' }
      ]
    },
    green: {
      caption: 'Reference implementation replaces position index with stable item ID.',
      badge: '3 / 3 PASSED (MACOS)',
      badgeClass: 'pass',
      lines: [
        { cls: 'log-cmd', text: '$ cp tasks/list-identity/reference/Selection.swift Sources/Calibration/' },
        { cls: 'log-cmd', text: '$ swift test' },
        { cls: 'log-muted', text: "Test Case 'SelectionTests/testReorder' passed" },
        { cls: 'log-muted', text: "Test Case 'SelectionTests/testDeletionAndReinsertion' passed" },
        { cls: 'log-muted', text: "Test Case 'SelectionTests/testInsertAndInvalidIndices' passed" },
        { cls: 'log-green', text: 'Executed 3 tests, with 0 failures' },
        { cls: 'log-green', text: 'GREEN: all three reference tests passed' }
      ]
    },
    sim: {
      caption: 'Fresh iPhone simulator verifies the same suite via xcodebuild.',
      badge: '3 / 3 SIMULATOR',
      badgeClass: 'info',
      lines: [
        { cls: 'log-cmd', text: '$ xcodebuild test -scheme Calibration \\' },
        { cls: 'log-cmd', text: '    -destination "platform=iOS Simulator,id=$device" \\' },
        { cls: 'log-cmd', text: '    -parallel-testing-enabled NO \\' },
        { cls: 'log-cmd', text: '    -only-testing:CalibrationTests/SelectionTests' },
        { cls: 'log-blue', text: 'Simulator: available iPhone runtime selected via xcrun simctl' },
        { cls: 'log-green', text: 'Executed 3 tests, with 0 failures' }
      ]
    }
  };

  const calLog = document.getElementById('calibration-log');
  const calCaption = document.getElementById('calibration-caption');
  const calBadge = document.getElementById('calibration-badge');
  const calPanel = document.getElementById('calibration-panel');

  function renderCalibration(stage) {
    const data = calibrationStages[stage];
    if (!data || !calLog) return;
    calLog.innerHTML = '';
    data.lines.forEach((line) => {
      const span = document.createElement('span');
      span.className = line.cls;
      span.textContent = line.text + '\n';
      calLog.appendChild(span);
    });
    calCaption.textContent = data.caption;
    calBadge.textContent = data.badge;
    calBadge.className = 'verdict-badge ' + data.badgeClass;
    document.querySelectorAll('.stage-tab').forEach((tab) => {
      const active = tab.getAttribute('data-stage') === stage;
      tab.setAttribute('aria-selected', String(active));
      if (active && calPanel) calPanel.setAttribute('aria-labelledby', tab.id);
    });
  }

  document.querySelectorAll('.stage-tab').forEach((tab) => {
    tab.addEventListener('click', () => renderCalibration(tab.getAttribute('data-stage')));
  });
  renderCalibration('red');

  /* ---------- Lightweight syntax highlighter (text-safe) ---------- */
  function escapeHtml(str) {
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  function highlightSwift(src) {
    const tokenRe = /(\/\/[^\n]*|"(?:\\.|[^"\\])*"|@[A-Za-z_]\w*|\b(?:struct|final|class|enum|func|mutating|private|public|internal|let|var|guard|else|if|return|case|do|try|await|catch|async|throws|typealias|import|where|init|self)\b|\b(?:Int|String|Bool|Void|Never|Row|Selection|SearchResult|SearchState|SearchModel|Task|Sendable|Equatable|Service)\b|\b\d+\b)/g;
    let out = '';
    let last = 0;
    let m;
    while ((m = tokenRe.exec(src)) !== null) {
      out += escapeHtml(src.slice(last, m.index));
      const tok = m[0];
      let cls = '';
      if (tok.startsWith('//')) cls = 'cm';
      else if (tok.startsWith('"')) cls = 'st';
      else if (tok.startsWith('@')) cls = 'at';
      else if (/^\d+$/.test(tok)) cls = 'nm';
      else if (/^(struct|final|class|enum|func|mutating|private|public|internal|let|var|guard|else|if|return|case|do|try|await|catch|async|throws|typealias|import|where|init|self)$/.test(tok)) cls = 'kw';
      else cls = 'ty';
      out += '<span class="' + cls + '">' + escapeHtml(tok) + '</span>';
      last = tokenRe.lastIndex;
    }
    return out + escapeHtml(src.slice(last));
  }

  function highlightJson(src) {
    const tokenRe = /("(?:\\.|[^"\\])*"(?=\s*:)|"(?:\\.|[^"\\])*"|\b(?:true|false|null)\b|\b\d+\b)/g;
    let out = '';
    let last = 0;
    let m;
    while ((m = tokenRe.exec(src)) !== null) {
      out += escapeHtml(src.slice(last, m.index));
      const tok = m[0];
      const after = src.slice(tokenRe.lastIndex);
      let cls = 'nm';
      if (tok.startsWith('"')) cls = /^\s*:/.test(after) ? 'kw' : 'st';
      else if (/^(true|false|null)$/.test(tok)) cls = 'ty';
      out += '<span class="' + cls + '">' + escapeHtml(tok) + '</span>';
      last = tokenRe.lastIndex;
    }
    return out + escapeHtml(src.slice(last));
  }

  /* ---------- Task Explorer (exact repo files) ---------- */
  const tasks = {
    'list-identity': {
      summary: 'Repair the model used by a SwiftUI list. Selecting an item must keep the same logical item selected after any reorder, insertion, or rename. Titles can repeat. Replacing the list without the selected item clears selection permanently until another selection.',
      meta: [
        ['ID / Revision', 'list-identity · rev 1'],
        ['Difficulty', 'easy'],
        ['Editable file', 'Selection.swift'],
        ['Platform / Runtime', 'iOS 17+ · SDK 26.0 · 26.2'],
        ['Limits', '900s · 30,000 tokens'],
        ['Starter digest', 'sha256:11db40c3…93e7']
      ],
      tests: [
        'SelectionTests/testReorder',
        'SelectionTests/testDeletionAndReinsertion',
        'SelectionTests/testInsertAndInvalidIndices'
      ],
      notesTitle: 'Public calibration task',
      notesBody: 'Starter compiles and fails SelectionTests/testReorder with identity-regression. No held-out performance claim is attached to this task.',
      wrongFixes: [],
      files: {
        starter: {
          name: 'tasks/list-identity/starter/Selection.swift',
          lang: 'swift',
          code: `struct Row {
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
}`
        },
        reference: {
          name: 'tasks/list-identity/reference/Selection.swift',
          lang: 'swift',
          code: `struct Row {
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
}`
        },
        manifest: {
          name: 'tasks/list-identity/task.json',
          lang: 'json',
          code: `{
  "schemaVersion": 1,
  "id": "list-identity",
  "revision": 1,
  "title": "Keep a list selection through a reorder",
  "platform": "iOS",
  "minimumOS": "17.0",
  "minimumSDK": "26.0",
  "simulatorRuntime": "26.2",
  "difficulty": {
    "level": "easy",
    "rationale": "One small file of model logic. The fix is to track identity instead of position."
  },
  "prompt": "README.md",
  "starter": "starter",
  "starterDigest": "sha256:11db40c3007c30faec217ce8653dd446fe35f626634fa774dbc39bd1f63793e7",
  "editable": ["Selection.swift"],
  "dependencies": [],
  "fixtureSeed": 0,
  "limits": {"wallSeconds": 900, "tokens": 30000},
  "grader": "grader",
  "reference": "reference",
  "requiredTests": [
    "SelectionTests/testReorder",
    "SelectionTests/testDeletionAndReinsertion",
    "SelectionTests/testInsertAndInvalidIndices"
  ],
  "license": "MIT",
  "provenance": {
    "origin": "Written for this repository with synthetic data.",
    "exposure": "public"
  }
}`
        }
      }
    },
    'search-cancellation': {
      summary: 'Repair the @Observable model behind a SwiftUI search field. Each call to search(_:) starts a new search, and only the newest call may change state—even when a service ignores cancellation and resolves late or fails with an error.',
      meta: [
        ['ID / Revision', 'search-cancellation · rev 1'],
        ['Difficulty', 'medium'],
        ['Editable file', 'SearchModel.swift'],
        ['Platform / Runtime', 'iOS 17+ · SDK 26.0 · 26.2'],
        ['Limits', '900s · 30,000 tokens'],
        ['Starter digest', 'sha256:a41e84cd…8399']
      ],
      tests: [
        'SearchModelTests/testSearchesInOrder',
        'SearchModelTests/testFailureThenRecovery',
        'SearchModelTests/testStateChangesAtOnce',
        'SearchModelTests/testNewestRequestFailsWithCancellationError',
        'SearchModelTests/testSpacesAreAQuery',
        'SearchModelTests/testCancellingTheTaskCancelsItsRequest',
        'SearchModelTests/testSameQueryIsANewSearch',
        'SearchModelTests/testLateResponse',
        'SearchModelTests/testLateResponseAfterNewerFailure',
        'SearchModelTests/testEarlyResponseWhileNewerIsPending',
        'SearchModelTests/testReturningToAnEarlierQuery',
        'SearchModelTests/testClearingTheQuery',
        'SearchModelTests/testLateFailure',
        'SearchModelTests/testReplacedRequestIsCancelled'
      ],
      notesTitle: 'Four documented wrong fixes included',
      notesBody: 'Public practice material (not a qualified held-out task). Verified against plausible incomplete fixes:',
      wrongFixes: ['cancel-only', 'check-success-only', 'ignore-only', 'match-query'],
      files: {
        starter: {
          name: 'tasks/search-cancellation/starter/SearchModel.swift',
          lang: 'swift',
          code: `import Observation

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
}`
        },
        reference: {
          name: 'tasks/search-cancellation/reference/SearchModel.swift',
          lang: 'swift',
          code: `import Observation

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
}`
        },
        manifest: {
          name: 'tasks/search-cancellation/task.json',
          lang: 'json',
          code: `{
  "schemaVersion": 1,
  "id": "search-cancellation",
  "revision": 1,
  "title": "Keep late search responses from replacing newer ones",
  "platform": "iOS",
  "minimumOS": "17.0",
  "minimumSDK": "26.0",
  "simulatorRuntime": "26.2",
  "difficulty": {
    "level": "medium",
    "rationale": "One small file, but cancelling the old task is not enough. Late results, late errors, repeated queries and clearing all need the same guard."
  },
  "prompt": "README.md",
  "starter": "starter",
  "starterDigest": "sha256:a41e84cde85262248f6ea35fad0345f6425fd55bcfba9b66203b8892fe5a8399",
  "editable": ["SearchModel.swift"],
  "dependencies": [],
  "fixtureSeed": 0,
  "limits": {"wallSeconds": 900, "tokens": 30000},
  "grader": "grader",
  "reference": "reference",
  "requiredTests": [
    "SearchModelTests/testSearchesInOrder",
    "SearchModelTests/testFailureThenRecovery",
    "SearchModelTests/testStateChangesAtOnce",
    "SearchModelTests/testNewestRequestFailsWithCancellationError",
    "SearchModelTests/testSpacesAreAQuery",
    "SearchModelTests/testCancellingTheTaskCancelsItsRequest",
    "SearchModelTests/testSameQueryIsANewSearch",
    "SearchModelTests/testLateResponse",
    "SearchModelTests/testLateResponseAfterNewerFailure",
    "SearchModelTests/testEarlyResponseWhileNewerIsPending",
    "SearchModelTests/testReturningToAnEarlierQuery",
    "SearchModelTests/testClearingTheQuery",
    "SearchModelTests/testLateFailure",
    "SearchModelTests/testReplacedRequestIsCancelled"
  ],
  "license": "MIT",
  "provenance": {
    "origin": "Written for this repository with synthetic data.",
    "exposure": "public"
  }
}`
        }
      }
    }
  };

  let activeTask = 'list-identity';
  let activeView = 'starter';

  const summaryEl = document.getElementById('task-summary');
  const metaEl = document.getElementById('task-meta');
  const testsEl = document.getElementById('task-tests');
  const testCountEl = document.getElementById('task-test-count');
  const notesEl = document.getElementById('task-notes');
  const codeEl = document.getElementById('task-code');
  const filenameEl = document.getElementById('task-filename');
  const copyTaskBtn = document.getElementById('copy-task-code');

  function renderTask() {
    const task = tasks[activeTask];
    if (!task || !summaryEl) return;

    summaryEl.textContent = task.summary;
    metaEl.innerHTML = task.meta.map(([k, v]) =>
      '<div class="meta-item"><span class="meta-key">' + escapeHtml(k) +
      '</span><span class="meta-val">' + escapeHtml(v) + '</span></div>'
    ).join('');

    testCountEl.textContent = task.tests.length + ' tests';
    testsEl.innerHTML = task.tests.map((t) => '<li>' + escapeHtml(t) + '</li>').join('');

    let noteHtml = '<strong>' + escapeHtml(task.notesTitle) + ':</strong> ' + escapeHtml(task.notesBody);
    if (task.wrongFixes.length) {
      noteHtml += '<div class="wrong-fix-list">' +
        task.wrongFixes.map((w) => '<span class="chip">' + escapeHtml(w) + '</span>').join('') +
        '</div>';
    }
    notesEl.innerHTML = noteHtml;

    const file = task.files[activeView];
    filenameEl.textContent = file.name;
    codeEl.innerHTML = file.lang === 'json' ? highlightJson(file.code) : highlightSwift(file.code);

    document.querySelectorAll('.task-pill').forEach((btn) => {
      const active = btn.getAttribute('data-task') === activeTask;
      btn.setAttribute('aria-selected', String(active));
      if (active) document.getElementById('task-panel').setAttribute('aria-labelledby', btn.id);
    });
    document.querySelectorAll('.code-tab').forEach((btn) => {
      btn.setAttribute('aria-selected', String(btn.getAttribute('data-view') === activeView));
    });
  }

  document.querySelectorAll('.task-pill').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeTask = btn.getAttribute('data-task');
      renderTask();
    });
  });

  document.querySelectorAll('.code-tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeView = btn.getAttribute('data-view');
      renderTask();
    });
  });

  if (copyTaskBtn) {
    copyTaskBtn.addEventListener('click', () => {
      copyText(tasks[activeTask].files[activeView].code, copyTaskBtn);
    });
  }

  renderTask();

  /* ---------- Interactive Failure-Mode Simulator ---------- */
  const simIdentityPane = document.getElementById('sim-identity-pane');
  const simSearchPane = document.getElementById('sim-search-pane');

  document.querySelectorAll('[data-sim]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = btn.getAttribute('data-sim');
      document.querySelectorAll('[data-sim]').forEach((b) =>
        b.setAttribute('aria-selected', String(b.getAttribute('data-sim') === target))
      );
      simIdentityPane.hidden = target !== 'identity';
      simSearchPane.hidden = target !== 'search';
    });
  });

  // list-identity simulation
  let nextRowId = 4;
  let simRows = [];
  let starterPos = 0;
  let refSelectedId = 1;

  function resetIdentitySim() {
    nextRowId = 4;
    simRows = [
      { id: 1, title: 'Alpha release checklist' },
      { id: 2, title: 'Draft' },
      { id: 3, title: 'Accessibility pass' }
    ];
    starterPos = 0;
    refSelectedId = 1;
    renderIdentitySim();
  }

  function renderIdentitySim() {
    const starterList = document.getElementById('sim-starter-rows');
    const refList = document.getElementById('sim-ref-rows');
    const starterStatus = document.getElementById('sim-starter-status');
    const refStatus = document.getElementById('sim-ref-status');
    if (!starterList || !refList) return;

    const starterSelectedId = (starterPos !== null && simRows[starterPos]) ? simRows[starterPos].id : null;
    const diverged = starterSelectedId !== refSelectedId;

    starterList.innerHTML = '';
    refList.innerHTML = '';

    simRows.forEach((row, index) => {
      const sDiv = document.createElement('button');
      sDiv.type = 'button';
      sDiv.className = 'sim-row' + (index === starterPos ? (diverged ? ' is-wrong' : ' is-selected') : '');
      sDiv.innerHTML = '<span>' + escapeHtml(row.title) + '</span><span class="sim-row-id">id ' + row.id + ' · idx ' + index + '</span>';
      sDiv.addEventListener('click', () => {
        starterPos = index;
        refSelectedId = row.id;
        renderIdentitySim();
      });
      starterList.appendChild(sDiv);

      const rDiv = document.createElement('button');
      rDiv.type = 'button';
      rDiv.className = 'sim-row' + (row.id === refSelectedId ? ' is-selected' : '');
      rDiv.innerHTML = '<span>' + escapeHtml(row.title) + '</span><span class="sim-row-id">id ' + row.id + ' · idx ' + index + '</span>';
      rDiv.addEventListener('click', () => {
        starterPos = index;
        refSelectedId = row.id;
        renderIdentitySim();
      });
      refList.appendChild(rDiv);
    });

    if (diverged) {
      starterStatus.className = 'sim-status bad';
      starterStatus.textContent = 'selectedID = ' + (starterSelectedId ?? 'nil') +
        ' (expected ' + (refSelectedId ?? 'nil') + ') — drifted!';
    } else {
      starterStatus.className = 'sim-status good';
      starterStatus.textContent = 'selectedID = ' + (starterSelectedId ?? 'nil') + ' (click any row to select)';
    }

    refStatus.className = 'sim-status good';
    refStatus.textContent = 'selectedID = ' + (refSelectedId ?? 'nil') +
      (refSelectedId === null ? ' — cleared when item disappeared' : ' — follows stable ID');
  }

  document.getElementById('id-prepend').addEventListener('click', () => {
    simRows.unshift({ id: nextRowId++, title: 'Draft' });
    renderIdentitySim();
  });
  document.getElementById('id-reverse').addEventListener('click', () => {
    simRows.reverse();
    renderIdentitySim();
  });
  document.getElementById('id-delete').addEventListener('click', () => {
    if (refSelectedId === null) return;
    simRows = simRows.filter((r) => r.id !== refSelectedId);
    refSelectedId = null;
    renderIdentitySim();
  });
  document.getElementById('id-reset').addEventListener('click', resetIdentitySim);
  resetIdentitySim();

  // search-cancellation simulation
  let srTimers = [];
  function clearSearchTimers() {
    srTimers.forEach((t) => window.clearTimeout(t));
    srTimers = [];
  }

  function runSearchRace(scenario) {
    clearSearchTimers();
    const sState = document.getElementById('sr-starter-state');
    const rState = document.getElementById('sr-ref-state');
    const sLog = document.getElementById('sr-starter-log');
    const rLog = document.getElementById('sr-ref-log');
    const sLines = [];
    const rLines = [];

    function update() {
      sLog.textContent = sLines.join('\n');
      rLog.textContent = rLines.join('\n');
    }

    sState.className = 'search-state-box';
    rState.className = 'search-state-box';
    sState.textContent = 'state = .loading';
    rState.textContent = 'state = .loading';
    sLines.push('t=0ms   search("ab")  → request #1 started');
    rLines.push('t=0ms   search("ab")  → newest=1, request #1 started');
    update();

    srTimers.push(window.setTimeout(() => {
      if (scenario === 'clear') {
        sState.textContent = 'state = .idle';
        rState.textContent = 'state = .idle';
        sLines.push('t=180ms search("")    → state = .idle (req #1 still running)');
        rLines.push('t=180ms search("")    → cancel #1, newest=2, state = .idle');
      } else {
        sState.textContent = 'state = .loading';
        rState.textContent = 'state = .loading';
        sLines.push('t=180ms search("abc") → request #2 started');
        rLines.push('t=180ms search("abc") → cancel #1, newest=2, request #2 started');
      }
      update();
    }, 260));

    if (scenario !== 'clear') {
      srTimers.push(window.setTimeout(() => {
        sState.textContent = 'state = .loaded(["abc"])';
        rState.textContent = 'state = .loaded(["abc"])';
        sLines.push('t=320ms #2 loaded     → state = .loaded(["abc"])');
        rLines.push('t=320ms #2 loaded     → 2 == newest ✓ .loaded(["abc"])');
        update();
      }, 620));
    }

    srTimers.push(window.setTimeout(() => {
      if (scenario === 'error') {
        sState.className = 'search-state-box bad';
        rState.className = 'search-state-box good';
        sState.textContent = 'state = .failed  ← WRONG';
        rState.textContent = 'state = .loaded(["abc"])  ✓';
        sLines.push('t=750ms #1 threw err  → overwrote valid results with .failed!');
        rLines.push('t=750ms #1 threw err  → guard 1 == 2 failed; ignored.');
      } else if (scenario === 'clear') {
        sState.className = 'search-state-box bad';
        rState.className = 'search-state-box good';
        sState.textContent = 'state = .loaded(["ab"])  ← WRONG';
        rState.textContent = 'state = .idle  ✓';
        sLines.push('t=750ms #1 loaded     → overwrote cleared .idle state!');
        rLines.push('t=750ms #1 loaded     → guard 1 == 2 failed; ignored.');
      } else {
        sState.className = 'search-state-box bad';
        rState.className = 'search-state-box good';
        sState.textContent = 'state = .loaded(["ab"])  ← WRONG';
        rState.textContent = 'state = .loaded(["abc"])  ✓';
        sLines.push('t=750ms #1 loaded     → stale "ab" replaced "abc"!');
        rLines.push('t=750ms #1 loaded     → guard 1 == 2 failed; ignored.');
      }
      update();
    }, 1050));
  }

  document.getElementById('sr-run-race').addEventListener('click', () => runSearchRace('stale'));
  document.getElementById('sr-run-clear').addEventListener('click', () => runSearchRace('clear'));
  document.getElementById('sr-run-error').addEventListener('click', () => runSearchRace('error'));
  document.getElementById('sr-reset').addEventListener('click', () => {
    clearSearchTimers();
    const sState = document.getElementById('sr-starter-state');
    const rState = document.getElementById('sr-ref-state');
    sState.className = 'search-state-box';
    rState.className = 'search-state-box';
    sState.textContent = 'state = .idle';
    rState.textContent = 'state = .idle';
    document.getElementById('sr-starter-log').textContent = 'Trigger a race above to observe request resolution order.';
    document.getElementById('sr-ref-log').textContent = 'Trigger a race above to observe request resolution order.';
  });

  /* ---------- Grader Outcome Explorer ---------- */
  const outcomes = [
    {
      name: 'passed',
      eligible: 'eligible: true',
      exitCode: 'exit 0',
      badge: 'pass',
      short: 'Every required test ran once and passed, with nothing unexpected.',
      detail: '{"outcome":"passed","eligible":true,"exitCode":0,"controlRequired":"passing"}'
    },
    {
      name: 'test-failure',
      eligible: 'eligible: true',
      exitCode: 'exit 1',
      badge: 'fail',
      short: 'A required test ran and failed while the control run passed.',
      detail: '{"outcome":"test-failure","eligible":true,"exitCode":1,"controlRequired":"passing"}'
    },
    {
      name: 'build-failure',
      eligible: 'eligible: true',
      exitCode: 'exit 1',
      badge: 'fail',
      short: 'The candidate did not compile against a passing control.',
      detail: '{"outcome":"build-failure","eligible":true,"exitCode":1,"controlRequired":"passing"}'
    },
    {
      name: 'timeout',
      eligible: 'eligible: true',
      exitCode: 'exit 1',
      badge: 'warn',
      short: 'The candidate ran out of wall time while the control passed.',
      detail: '{"outcome":"timeout","eligible":true,"exitCode":1,"controlRequired":"passing"}'
    },
    {
      name: 'infrastructure-failure',
      eligible: 'eligible: false',
      exitCode: 'exit 3',
      badge: 'info',
      short: 'The control failed too, or the SDK or simulator is wrong for the task.',
      detail: '{"outcome":"infrastructure-failure","eligible":false,"exitCode":3,"fixture":"wrong-simulator (26.5 vs 26.2)"}'
    },
    {
      name: 'invalid',
      eligible: 'eligible: null',
      exitCode: 'exit 3',
      badge: 'warn',
      short: 'Evidence is missing, skipped, duplicated, v1 (no environment), or contradictory.',
      detail: '{"outcome":"invalid","eligible":null,"exitCode":3,"fixtures":["version-1","contradictory-simulator"]}'
    }
  ];

  const outcomeGrid = document.getElementById('outcome-grid');
  const outcomeDetail = document.getElementById('outcome-detail');

  function selectOutcome(index) {
    const o = outcomes[index];
    if (!outcomeDetail) return;
    outcomeDetail.innerHTML =
      '<span>' + escapeHtml(o.detail) + '</span>' +
      '<span class="verdict-badge ' + o.badge + '">' + escapeHtml(o.exitCode) + '</span>';
    outcomeGrid.querySelectorAll('.outcome-btn').forEach((btn, i) => {
      btn.setAttribute('aria-selected', String(i === index));
    });
  }

  if (outcomeGrid) {
    outcomes.forEach((o, i) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'outcome-btn';
      btn.setAttribute('role', 'tab');
      btn.setAttribute('aria-selected', String(i === 0));
      btn.innerHTML =
        '<div class="outcome-head">' +
          '<span class="outcome-name">' + escapeHtml(o.name) + '</span>' +
          '<span class="outcome-elig">' + escapeHtml(o.eligible) + '</span>' +
        '</div>' +
        '<span class="outcome-desc">' + escapeHtml(o.short) + '</span>';
      btn.addEventListener('click', () => selectOutcome(i));
      outcomeGrid.appendChild(btn);
    });
    selectOutcome(0);
  }

  /* ---------- Subtle scroll reveal ---------- */
  const revealEls = document.querySelectorAll('[data-reveal]');
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible');
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.08 });
    revealEls.forEach((el) => observer.observe(el));
  } else {
    revealEls.forEach((el) => el.classList.add('is-visible'));
  }
})();
