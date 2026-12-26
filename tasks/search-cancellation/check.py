"""Check the starter, the reference and every wrong fix against the grader.

    python3 tasks/search-cancellation/check.py
    python3 tasks/search-cancellation/check.py --repeat 10
    python3 tasks/search-cancellation/check.py --simulator <udid>

Each run builds in a new temporary directory. This proves that the public task
grades its own fixtures correctly. It is not a scorer for untrusted submissions.
"""
import argparse
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

TASK = pathlib.Path(__file__).resolve().parent
REQUIRED = json.loads((TASK / "task.json").read_text("utf-8"))["requiredTests"]
STALE = {
    "testSameQueryIsANewSearch",
    "testLateResponse", "testLateResponseAfterNewerFailure",
    "testEarlyResponseWhileNewerIsPending", "testReturningToAnEarlierQuery",
    "testClearingTheQuery", "testLateFailure",
}
# Each version, the tests it must fail and one named assertion it must trip.
EXPECTED = {
    "starter": (STALE | {"testReplacedRequestIsCancelled"}, "stale-response"),
    "reference": (set(), None),
    "wrong-fixes/cancel-only": (STALE, "stale-response"),
    "wrong-fixes/match-query": (
        {"testSameQueryIsANewSearch", "testReturningToAnEarlierQuery"}, "stale-same-query"),
    "wrong-fixes/check-success-only": (
        {"testLateFailure", "testNewestRequestFailsWithCancellationError"}, "stale-failure"),
    "wrong-fixes/ignore-only": ({"testReplacedRequestIsCancelled"}, "replaced-not-cancelled"),
}
PACKAGE = """// swift-tools-version: 6.0
import PackageDescription
let package = Package(
    name: "SearchTask",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [.library(name: "SearchTask", targets: ["SearchTask"])],
    targets: [
        .target(name: "SearchTask"),
        .testTarget(name: "SearchTaskTests", dependencies: ["SearchTask"])
    ]
)
"""
# "-[Module.Suite test]" on Apple platforms, "Suite.test" elsewhere.
RESULT = re.compile(r"Test Case '(?:-\[\w+\.)?(\w+)[ .](\w+)\]?' (passed|failed)")


def run(version, simulator):
    """Return the test process's exit code and output."""
    with tempfile.TemporaryDirectory() as scratch:
        root = pathlib.Path(scratch)
        (root / "Package.swift").write_text(PACKAGE)
        shutil.copytree(TASK / version, root / "Sources/SearchTask")
        shutil.copytree(TASK / "grader", root / "Tests/SearchTaskTests")
        command = ["swift", "test"]
        if simulator:
            command = [
                "xcodebuild", "test", "-scheme", "SearchTask",
                "-destination", f"platform=iOS Simulator,id={simulator}",
                "-parallel-testing-enabled", "NO", "-derivedDataPath", str(root / "build"),
            ]
        result = subprocess.run(command, cwd=root, text=True, errors="replace",
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return result.returncode, result.stdout


def problems(version, code, output):
    """Return reasons this run differs from the expected one."""
    failing, assertion = EXPECTED[version]
    wanted = {name: "failed" if name.split("/")[1] in failing else "passed" for name in REQUIRED}
    seen = [(f"{suite}/{test}", verdict) for suite, test, verdict in RESULT.findall(output)]
    found = []
    if not seen:
        found.append("no test ran, so this says nothing about the code")
    elif len(seen) != len(wanted) or dict(seen) != wanted:
        found.append(f"expected {wanted}, got {seen}")
    if (code != 0) != bool(failing):
        found.append(f"unexpected exit code {code}")
    if assertion and not re.search(rf"XCTAssertEqual failed.* - {assertion}\n", output):
        found.append(f"assertion {assertion} did not fail")
    return found


def main():
    parser = argparse.ArgumentParser(description="Check the task's own fixtures.")
    parser.add_argument("versions", nargs="*", metavar="version",
                        help="only these, such as reference or wrong-fixes/cancel-only")
    parser.add_argument("--repeat", type=int, default=1, help="fresh runs of each version")
    parser.add_argument("--simulator", metavar="UDID", help="use this iOS simulator")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    unknown = set(args.versions) - set(EXPECTED)
    if unknown:
        parser.error(f"unknown version {', '.join(sorted(unknown))}")
    unexpected = 0
    for version in args.versions or EXPECTED:
        failing = EXPECTED[version][0]
        matched = 0
        for attempt in range(1, args.repeat + 1):
            code, output = run(version, args.simulator)
            found = problems(version, code, output)
            if found:
                print(f"{version}, run {attempt}:", *found, output, sep="\n")
            matched += not found
        unexpected += args.repeat - matched
        print(f"{version} (should pass {len(REQUIRED) - len(failing)}, fail {len(failing)}): "
              f"{matched}/{args.repeat} runs match", flush=True)
    sys.exit(int(unexpected > 0))


if __name__ == "__main__":
    main()
