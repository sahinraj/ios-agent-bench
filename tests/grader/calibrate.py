"""Grade the public calibration task from real simulator results. Needs macOS and Xcode.

    python3 tests/grader/calibrate.py

Builds the reference, the broken starter, a candidate that does not compile and one
that exits early. The reference run is the control for all of them. If another iOS
simulator is installed, the reference runs there too: that trial must be excluded, and
swapping in the report from the right simulator must make it invalid.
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


def installed_simulators():
    """Return (runtime, iPhone UDID) for each available iOS runtime, newest first."""
    listing = json.loads(output("xcrun", "simctl", "list", "-j"))
    found = []
    for runtime in listing["runtimes"]:
        phones = [device["udid"] for device in listing["devices"].get(runtime["identifier"], ())
                  if device["isAvailable"] and device["name"].startswith("iPhone")]
        if runtime["isAvailable"] and ".iOS-" in runtime["identifier"] and phones:
            found.append((runtime, phones[0]))
    return sorted(found, key=lambda pair: grade.release(pair[0]["version"]), reverse=True)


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
        "schemaVersion": 2, "taskId": "list-identity", "taskRevision": 1,
        "environmentId": "calibration", "environment": environment,
        "status": status, "exitCode": code}))
    return evidence


def report(name, verdict, expected):
    """Print one verdict and return whether it was expected."""
    correct = verdict["outcome"] in expected
    print(f"{'ok ' if correct else 'BAD'} {name}: {verdict['outcome']}")
    for reason in verdict["reasons"]:
        print("     ", reason)
    return correct


def main():
    wanted = json.loads(MANIFEST.read_text())["simulatorRuntime"]
    supported, others = [], []
    for pair in installed_simulators():
        match = grade.release(pair[0]["version"]) == grade.release(wanted)
        (supported if match else others).append(pair)
    if not supported:
        sys.exit(f"No iPhone simulator with iOS {wanted}. Install it in Xcode's settings.")
    runtime, simulator = supported[0]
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
    with tempfile.TemporaryDirectory() as scratch:
        scratch = pathlib.Path(scratch)
        runs = {name: run(name, source, scratch, environment, simulator)
                for name, (source, _) in candidates.items()}
        correct = [report(name, grade.grade(MANIFEST, runs[name], runs["reference"]), expected)
                   for name, (_, expected) in candidates.items()]
        if others:
            runtime, simulator = others[0]
            print("Unsupported simulator:", runtime["version"])
            wrong = run("wrong-simulator", reference, scratch, describe(runtime), simulator)
            correct.append(report("wrong-simulator", grade.grade(MANIFEST, wrong, wrong),
                                  {"infrastructure-failure"}))
            contradictory = scratch / "contradictory"
            shutil.copytree(wrong, contradictory)
            shutil.copy(runs["reference"] / "results.json", contradictory)
            correct.append(report("contradictory-simulator",
                                  grade.grade(MANIFEST, contradictory, wrong), {"invalid"}))
        else:
            print("Skipped the unsupported simulator checks: no other iOS runtime is installed")
    return int(not all(correct))


if __name__ == "__main__":
    sys.exit(main())
