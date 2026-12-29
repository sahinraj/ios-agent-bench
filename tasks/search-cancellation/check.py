"""Check the starter, the reference and every wrong fix against the grader.

    python3 tasks/search-cancellation/check.py
    python3 tasks/search-cancellation/check.py --repeat 10
    python3 tasks/search-cancellation/check.py --simulator

Each run builds in a new temporary directory. On a Mac, test results come from the
xcresult bundle. Linux has no such bundle, so results there come from the log and are
only a quick development check. This checks the task's own files. It does not score
submissions.
"""
import argparse
import json
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile

TASK = pathlib.Path(__file__).resolve().parent
MANIFEST = json.loads((TASK / "task.json").read_text("utf-8"))
REQUIRED = MANIFEST["requiredTests"]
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
LOG_RESULT = re.compile(r"Test Case '(\w+)\.(\w+)' (passed|failed)")
RUNTIME = re.compile(r"\.iOS-([0-9]+(?:-[0-9]+)+)$")


def tool(*command):
    return subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE).stdout


def numbers(version):
    return tuple(map(int, version.split(".")))


def pick_simulator():
    """Return an iPhone on the newest patch release of the manifest's runtime, or exit."""
    sdk = tool("xcrun", "--sdk", "iphonesimulator", "--show-sdk-version").strip()
    if numbers(sdk) < numbers(MANIFEST["minimumSDK"]):
        sys.exit(f"SDK {sdk} is older than minimumSDK {MANIFEST['minimumSDK']}")
    wanted = MANIFEST["simulatorRuntime"]
    devices = json.loads(tool("xcrun", "simctl", "list", "devices", "available", "-j"))["devices"]
    matching = []
    for name, found in devices.items():
        runtime = RUNTIME.search(name)
        version = numbers(runtime[1].replace("-", ".")) if runtime else ()
        if version[:2] == numbers(wanted):
            matching += [(version, device["udid"]) for device in found
                         if device["name"].startswith("iPhone")]
    if not matching:
        sys.exit(f"No available iPhone simulator on iOS {wanted}, which task.json requires")
    version, udid = max(matching, key=lambda match: match[0])
    print(f"iPhone simulator on iOS {'.'.join(map(str, version))}, SDK {sdk}", flush=True)
    return udid


def read_bundle(bundle):
    """Return ([(test ID, result)], failure messages) from an xcresult bundle."""
    if not bundle.exists():
        return [], []
    report = json.loads(tool(
        "xcrun", "xcresulttool", "get", "test-results", "tests", "--path", str(bundle)))
    results, messages, pending = [], [], list(report["testNodes"])
    while pending:
        node = pending.pop()
        pending += node.get("children", [])
        if node["nodeType"] == "Test Case":
            name = node.get("nodeIdentifier", "unidentified").replace("()", "")
            results.append((name, node.get("result", "unknown").lower()))
        elif node["nodeType"] == "Failure Message":
            messages.append(node["name"])
    return results, messages


def run(version, destination):
    """Return (exit code, [(test ID, result)], failure messages, log) for one fresh build."""
    with tempfile.TemporaryDirectory() as scratch:
        root = pathlib.Path(scratch)
        (root / "Package.swift").write_text(PACKAGE)
        shutil.copytree(TASK / version, root / "Sources/SearchTask")
        shutil.copytree(TASK / "grader", root / "Tests/SearchTaskTests")
        bundle = root / "tests.xcresult"
        command = ["swift", "test"]
        if destination:
            command = [
                "xcodebuild", "test", "-scheme", "SearchTask", "-destination", destination,
                "-parallel-testing-enabled", "NO", "-derivedDataPath", str(root / "build"),
                "-resultBundlePath", str(bundle),
            ]
        done = subprocess.run(command, cwd=root, text=True, errors="replace",
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if destination:
            results, messages = read_bundle(bundle)
        else:
            results = [(f"{suite}/{test}", result)
                       for suite, test, result in LOG_RESULT.findall(done.stdout)]
            messages = done.stdout.splitlines()
        return done.returncode, results, messages, done.stdout + done.stderr


def problems(version, code, results, messages):
    """Return reasons this run differs from the expected one."""
    failing, assertion = EXPECTED[version]
    wanted = {name: "failed" if name.split("/")[1] in failing else "passed" for name in REQUIRED}
    found = []
    if not results:
        found.append("no test ran, so this says nothing about the code")
    elif sorted(results) != sorted(wanted.items()):
        found.append(f"expected {wanted}, got {results}")
    if (code != 0) != bool(failing):
        found.append(f"unexpected exit code {code}")
    if assertion and not any("XCTAssertEqual failed" in message
                             and message.endswith(f" - {assertion}") for message in messages):
        found.append(f"assertion {assertion} did not fail")
    return found


def main():
    parser = argparse.ArgumentParser(description="Check the task's own fixtures.")
    parser.add_argument("versions", nargs="*", metavar="version",
                        help="only these, such as reference or wrong-fixes/cancel-only")
    parser.add_argument("--repeat", type=int, default=1, help="fresh runs of each version")
    parser.add_argument("--simulator", action="store_true",
                        help="use an iPhone simulator on the manifest's runtime")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    unknown = set(args.versions) - set(EXPECTED)
    if unknown:
        parser.error(f"unknown version {', '.join(sorted(unknown))}")
    destination = None
    if args.simulator:
        destination = f"platform=iOS Simulator,id={pick_simulator()}"
    elif sys.platform == "darwin":
        destination = f"platform=macOS,arch={platform.machine()}"
    unexpected = 0
    for version in args.versions or EXPECTED:
        failing = EXPECTED[version][0]
        matched = 0
        for attempt in range(1, args.repeat + 1):
            code, results, messages, output = run(version, destination)
            found = problems(version, code, results, messages)
            if found:
                print(f"{version}, run {attempt}:", *found, output, sep="\n")
            matched += not found
        unexpected += args.repeat - matched
        print(f"{version} (should pass {len(REQUIRED) - len(failing)}, fail {len(failing)}): "
              f"{matched}/{args.repeat} runs match", flush=True)
    sys.exit(int(unexpected > 0))


if __name__ == "__main__":
    main()
