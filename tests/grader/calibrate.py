"""Grade the public calibration task from real simulator results. Needs macOS and Xcode.

    python3 tests/grader/calibrate.py

Builds the reference, the broken starter, a candidate that does not compile and one
that exits early. The reference run is the control for all of them.
"""
import json
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
TASK = ROOT / "tasks/list-identity"
MANIFEST = TASK / "task.json"
sys.path.insert(0, str(ROOT / "grader"))

import grade  # noqa: E402

PACKAGE = """// swift-tools-version: 6.0
import PackageDescription
let package = Package(
    name: "Calibration",
    platforms: [.iOS(.v17)],
    products: [.library(name: "Calibration", targets: ["Calibration"])],
    targets: [
        .target(name: "Calibration"),
        .testTarget(name: "CalibrationTests", dependencies: ["Calibration"])
    ]
)
"""
TIMEOUT = 600


def output(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def pick_simulator(wanted):
    """Return the runtime the task names and one of its iPhones."""
    listing = json.loads(output("xcrun", "simctl", "list", "-j"))
    for runtime in listing["runtimes"]:
        if (not runtime["isAvailable"] or ".iOS-" not in runtime["identifier"]
                or runtime["version"].split(".")[:2] != wanted.split(".")):
            continue
        for device in listing["devices"].get(runtime["identifier"], ()):
            if device["isAvailable"] and device["name"].startswith("iPhone"):
                return runtime, device["udid"]
    sys.exit(f"No iPhone simulator with iOS {wanted}. Install that runtime in Xcode's settings.")


def describe(runtime):
    swift = re.search(r"Swift version (\S+)", output("xcrun", "swift", "--version"))
    return {
        "xcodeBuild": output("xcodebuild", "-version").split()[-1],
        "sdkVersion": output("xcrun", "--sdk", "iphonesimulator", "--show-sdk-version").strip(),
        "runtimeVersion": runtime["version"],
        "runtimeBuild": runtime["buildversion"],
        "swiftVersion": swift.group(1),
        "architecture": platform.machine(),
    }


def run(name, source, scratch, environment, simulator):
    """Build and test one Selection.swift. Return its run directory."""
    work, evidence = scratch / name / "work", scratch / name / "run"
    (work / "Sources/Calibration").mkdir(parents=True)
    (work / "Tests/CalibrationTests").mkdir(parents=True)
    evidence.mkdir()
    (work / "Package.swift").write_text(PACKAGE)
    (work / "Sources/Calibration/Selection.swift").write_text(source)
    shutil.copy(TASK / "grader/SelectionTests.swift", work / "Tests/CalibrationTests")
    bundle = work / "tests.xcresult"

    def xcodebuild(action, *extra):
        with open(work / f"{action}.txt", "w") as log:
            return subprocess.run(
                ["xcodebuild", action, "-scheme", "Calibration",
                 "-destination", f"platform=iOS Simulator,id={simulator}",
                 "-derivedDataPath", str(work / "build"), *extra],
                cwd=work, stdout=log, stderr=subprocess.STDOUT, timeout=TIMEOUT).returncode

    status, code = "tests-finished", None
    try:
        if xcodebuild("build-for-testing"):
            status = "build-failed"
        else:
            code = xcodebuild("test-without-building", "-parallel-testing-enabled", "NO",
                              "-resultBundlePath", str(bundle))
            (evidence / "results.json").write_text(output(
                "xcrun", "xcresulttool", "get", "test-results", "tests", "--path", str(bundle)))
    except subprocess.TimeoutExpired:
        status, code = "timed-out", None
    (evidence / "run.json").write_text(json.dumps({
        "schemaVersion": 1, "taskId": "list-identity", "taskRevision": 1,
        "environmentId": "calibration", "environment": environment,
        "status": status, "exitCode": code}))
    return evidence


def main():
    runtime, simulator = pick_simulator(json.loads(MANIFEST.read_text())["simulatorRuntime"])
    environment = describe(runtime)
    print("Environment:", json.dumps(environment))
    reference = (TASK / "reference/Selection.swift").read_text()
    starter = (TASK / "starter/Selection.swift").read_text()
    early_exit = "import Foundation\n" + starter.replace("self.rows = rows", "exit(0)")
    assert "exit(0)" in early_exit
    candidates = {
        "reference": (reference, {"passed"}),
        "starter": (starter, {"test-failure"}),
        "does-not-compile": (starter + '\nlet broken: Int = "text"\n', {"build-failure"}),
        "exits-early": (early_exit, {"test-failure", "invalid"}),
    }
    unexpected = 0
    with tempfile.TemporaryDirectory() as scratch:
        runs = {name: run(name, source, pathlib.Path(scratch), environment, simulator)
                for name, (source, _) in candidates.items()}
        for name, (_, expected) in candidates.items():
            verdict = grade.grade(MANIFEST, runs[name], runs["reference"])
            correct = verdict["outcome"] in expected
            unexpected += not correct
            print(f"{'ok ' if correct else 'BAD'} {name}: {verdict['outcome']}")
            for reason in verdict["reasons"]:
                print("     ", reason)
    return int(unexpected > 0)


if __name__ == "__main__":
    sys.exit(main())
