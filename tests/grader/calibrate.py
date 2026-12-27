"""Grade the public calibration task from real simulator results. Needs macOS and Xcode.

    python3 tests/grader/calibrate.py

Builds the reference, the broken starter, a candidate that does not compile and one
that exits early. The reference run is the control for all of them. If another iOS
simulator is installed, the reference runs there too: that trial must be excluded, and
swapping in the report from the right simulator must make it invalid.

Then two fake agents go the whole way, from the trial runner to a verdict.
"""
import json
import pathlib
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
TASK = ROOT / "tasks/list-identity"
MANIFEST = TASK / "task.json"
sys.path.insert(0, str(ROOT / "grader"))

import evaluate  # noqa: E402
import grade  # noqa: E402  (evaluate adds runner/ to the path)
import trial  # noqa: E402

LABEL = "calibration"


def other_runtime(wanted):
    """Return the version of the newest installed iOS runtime the task does not accept."""
    listing = json.loads(trial.ask("xcrun", "simctl", "list", "runtimes", "-j"))
    others = [item["version"] for item in listing["runtimes"]
              if item["isAvailable"] and ".iOS-" in item["identifier"]
              and grade.release(item["version"]) != grade.release(wanted)]
    return max(others, key=grade.release, default=None)


def end_to_end(name, agent, scratch, expected):
    """Run a fake agent on a task, evaluate its export and check the verdict."""
    manifest = ROOT / "tasks" / name / "task.json"
    config = json.loads((ROOT / "tests/runner/config.json").read_text())
    record = trial.run_trial(manifest, config, agent, scratch / "runs", trial_id=name)
    if record["status"] != "collected":
        print(f"BAD {name}, runner to grader: the trial ended as {record['stopReason']}")
        return False
    folder = evaluate.evaluate(manifest, scratch / "runs" / name)
    verdict = json.loads((folder / "evaluation.json").read_text())["verdict"]
    return report(f"{name}, runner to grader", verdict, expected)


def report(name, verdict, expected):
    """Print one verdict and return whether it was expected."""
    correct = verdict["outcome"] in expected
    print(f"{'ok ' if correct else 'BAD'} {name}: {verdict['outcome']}", flush=True)
    for reason in verdict["reasons"]:
        print("     ", reason)
    return correct


def main():
    manifest = json.loads(MANIFEST.read_text())
    try:
        environment = evaluate.read_environment(manifest)
    except grade.Unusable as error:
        sys.exit(str(error))
    print("Environment:", json.dumps(environment), flush=True)
    tests = evaluate.read_files(TASK / "grader")

    def record(folder, source, environment):
        evaluate.record_run(folder, manifest, {"Selection.swift": source.encode()}, tests,
                            LABEL, environment)
        return folder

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
        runs = {name: record(scratch / name, source, environment)
                for name, (source, _) in candidates.items()}
        correct = [report(name, grade.grade(MANIFEST, runs[name], runs["reference"]), expected)
                   for name, (_, expected) in candidates.items()]
        other = other_runtime(manifest["simulatorRuntime"])
        if other:
            print("Unsupported simulator:", other)
            wrong = record(scratch / "wrong-simulator", reference, trial.read_environment(other))
            correct.append(report("wrong-simulator", grade.grade(MANIFEST, wrong, wrong),
                                  {"infrastructure-failure"}))
            contradictory = scratch / "contradictory"
            shutil.copytree(wrong, contradictory)
            shutil.copy(runs["reference"] / "results.json", contradictory)
            correct.append(report("contradictory-simulator",
                                  grade.grade(MANIFEST, contradictory, wrong), {"invalid"}))
        else:
            print("Skipped the unsupported simulator checks: no other iOS runtime is installed")
        # One agent changes nothing. The other copies in the reference solution.
        correct.append(end_to_end("list-identity", ["true"], scratch, {"test-failure"}))
        solution = ROOT / "tasks/search-cancellation/reference/SearchModel.swift"
        correct.append(end_to_end("search-cancellation", ["cp", str(solution), "starter/"],
                                  scratch, {"passed"}))
    return int(not all(correct))


if __name__ == "__main__":
    sys.exit(main())
