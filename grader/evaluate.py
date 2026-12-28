"""Build and test one collected trial, record the evidence and grade it. Needs Xcode.

    python3 grader/evaluate.py tasks/list-identity/task.json runs/TRIAL_ID

The candidate is rebuilt from the task's starter and the trial's patch. The reference
goes through the same steps first, as the control. This runs candidate code, so read
grader/README.md for what it does not isolate.
"""
import argparse
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "runner"))

import grade  # noqa: E402
import trial  # noqa: E402
import validate  # noqa: E402  (grade adds schema/ to the path)

BUILD_SECONDS = BOOT_SECONDS = TEST_SECONDS = 600
KEPT_VARIABLES = (*trial.KEPT_VARIABLES, "HOME", "TMPDIR", "USER")
TOOL_ERRORS = (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError)
PACKAGE = """// swift-tools-version: 6.0
import PackageDescription
let package = Package(
    name: "{module}",
    platforms: [.iOS("{minimum}")],
    products: [.library(name: "{module}", targets: ["{module}"])],
    targets: [
        .target(name: "{module}"),
        .testTarget(name: "{module}Tests", dependencies: ["{module}"])
    ]
)
"""


def read_files(root):
    """Return {name: bytes} for a directory of plain files."""
    files = {}
    for name, data, problem in trial.read_tree(root):
        if problem:
            raise grade.Unusable(f"{name} {problem}")
        files[name] = data
    return files


def digest(files):
    """Return the digest schema/validate.py gives a directory holding these files."""
    with tempfile.TemporaryDirectory(prefix="evaluate-") as scratch:
        root = pathlib.Path(scratch).resolve() / "files"
        trial.write_tree(root, files)
        return validate.starter_digest(root)


def module_name(tests):
    """Return the module the task's tests import. The manifest does not name it."""
    source = b"\n".join(data for name, data in tests.items() if name.endswith(".swift"))
    names = set(re.findall(rb"^@testable import ([A-Za-z_][A-Za-z0-9_]*)\s*$", source, re.M))
    if len(names) != 1:
        raise grade.Unusable("the task's tests must use @testable import for exactly one module")
    return names.pop().decode()


def read_trial(folder, manifest):
    record = grade.read_json(folder / "trial.json")
    version = record.get("schemaVersion") if isinstance(record, dict) else None
    if grade.is_integer(version) and version == 1:
        raise grade.Unusable("trial.json schemaVersion 1 does not record the toolchain. "
                             "Run the trial again with the current runner")
    if not grade.is_integer(version) or version not in (2, 3):
        raise grade.Unusable("trial.json schemaVersion must be 2 or 3")
    if record.get("status") != "collected":
        raise grade.Unusable(f"trial.json status is {record.get('status')!r}, not 'collected', "
                             "so there is nothing to build")
    # Version 2 has no agentLaunched, but a collected trial's agent must have run.
    if version == 3 and record.get("agentLaunched") is not True:
        raise grade.Unusable("trial.json is 'collected', but agentLaunched is not true")
    for field, wanted in (("taskId", manifest["id"]), ("taskRevision", manifest["revision"]),
                          ("starterDigest", manifest["starterDigest"])):
        # The type matters too, because Python calls 1, 1.0 and true equal.
        if type(record.get(field)) is not type(wanted) or record[field] != wanted:
            raise grade.Unusable(f"trial.json {field} does not match the task")
    for field, wanted in (("stopReason", "completed"), ("violations", [])):
        if record.get(field) != wanted:
            raise grade.Unusable(f"trial.json is 'collected', but {field} is not {wanted!r}")
    if not isinstance(record.get("candidateDigest"), str):
        raise grade.Unusable("trial.json is 'collected', but candidateDigest is not a string")
    if not trial.is_text(record.get("environmentId")):
        raise grade.Unusable("trial.json environmentId must be a non-empty string")
    return record


def read_patch(path):
    if path.is_symlink() or not path.is_file():
        raise grade.Unusable(f"{path.name} is missing or not a regular file")
    return path.read_bytes()


def apply_patch(starter, patch, editable, digest):
    """Return the starter with the patch applied, if it is exactly what the runner exported."""
    with tempfile.TemporaryDirectory(prefix="evaluate-") as scratch:
        scratch = pathlib.Path(scratch).resolve()
        root = scratch / "starter"
        trial.write_tree(root, starter)
        if patch:  # Git treats an empty patch as an error.
            # Ignore the maintainer's Git configuration and any repository around the scratch folder.
            env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(scratch),
                   "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                   "GIT_CEILING_DIRECTORIES": str(scratch)}
            done = subprocess.run(["git", "apply", "-p1", "--whitespace=nowarn"], cwd=root,
                                  env=env, input=patch, capture_output=True, timeout=60)
            if done.returncode:
                raise grade.Unusable("candidate.patch does not apply to the starter")
        candidate = read_files(root)
        if set(candidate) != set(starter):
            raise grade.Unusable("candidate.patch adds or removes files: "
                                 + ", ".join(sorted(set(candidate) ^ set(starter))))
        changed = {name for name in starter if starter[name] != candidate[name]}
        if changed - set(editable):
            raise grade.Unusable("candidate.patch changes files outside editable: "
                                 + ", ".join(sorted(changed - set(editable))))
        if validate.starter_digest(root) != digest:
            raise grade.Unusable("candidate.patch does not give the trial's candidateDigest")
    return candidate


def read_environment(manifest):
    try:
        environment = trial.read_environment(manifest["simulatorRuntime"])
        trial.require_environment(environment, manifest)
    except TOOL_ERRORS as error:
        raise grade.Unusable(f"cannot read the toolchain: {error!r}") from error
    except trial.EnvironmentMismatch as error:
        raise grade.Unusable(str(error)) from error
    return environment


def run(command, seconds, log, cwd=None):
    """Return the command's exit code, or None if it ran out of time."""
    env = {name: os.environ[name] for name in KEPT_VARIABLES if name in os.environ}
    with open(log, "wb") as output, subprocess.Popen(
            command, cwd=cwd, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT) as process:
        try:
            return process.wait(seconds)
        except subprocess.TimeoutExpired:
            return None
        finally:
            trial.kill_group(process)


def create_simulator(build):
    """Create an iPhone on the runtime with this build number and return its UDID."""
    listing = json.loads(trial.ask("xcrun", "simctl", "list", "runtimes", "-j"))
    runtime = next(item for item in listing["runtimes"]
                   if item["buildversion"] == build and ".iOS-" in item["identifier"]
                   and item["isAvailable"])
    phones = [device["identifier"] for device in runtime["supportedDeviceTypes"]
              if device["productFamily"] == "iPhone"]
    return trial.ask("xcrun", "simctl", "create", "ios-agent-bench", phones[-1],
                     runtime["identifier"]).strip()


def delete_simulator(simulator, folder):
    for action in ("shutdown", "delete"):  # Shutting down fails if it never started.
        code = run(["xcrun", "simctl", action, simulator], 120, folder / f"{action}.log")
    if code != 0:  # None means that it ran out of time.
        print(f"could not delete simulator {simulator}", file=sys.stderr)


def build_and_test(work, module, simulator, folder):
    """Return the status and exit code for run.json, and write results.json if tests ran."""
    def xcodebuild(action, seconds, *options):
        return run(["xcodebuild", action, "-scheme", module,
                    "-destination", f"platform=iOS Simulator,id={simulator}",
                    "-derivedDataPath", str(work / "build"), *options],
                   seconds, folder / f"{action}.log", cwd=work)

    code = xcodebuild("build-for-testing", BUILD_SECONDS)
    if code != 0:
        return ("timed-out" if code is None else "build-failed"), None
    if run(["xcrun", "simctl", "bootstatus", simulator, "-b"], BOOT_SECONDS,
           folder / "boot.log") != 0:
        return "infrastructure-error", None
    bundle = work / "tests.xcresult"
    code = xcodebuild("test-without-building", TEST_SECONDS, "-parallel-testing-enabled", "NO",
                      "-resultBundlePath", str(bundle))
    if code is None:
        return "timed-out", None
    try:
        report = trial.ask("xcrun", "xcresulttool", "get", "test-results", "tests",
                           "--path", str(bundle))
    except TOOL_ERRORS:
        return "tests-finished", code  # The grader calls a missing report invalid.
    (folder / "results.json").write_text(report, "utf-8")
    return "tests-finished", code


def record_run(folder, manifest, sources, tests, environment_id, environment):
    """Build and test sources in a new checkout and simulator, leaving evidence in folder."""
    module = module_name(tests)
    folder.mkdir()
    status, code, simulator = "infrastructure-error", None, None
    with tempfile.TemporaryDirectory(prefix="evaluate-") as work:
        work = pathlib.Path(work).resolve()
        package = PACKAGE.format(module=module, minimum=manifest["minimumOS"])
        trial.write_tree(work, {
            "Package.swift": package.encode(),
            **{f"Sources/{module}/{name}": data for name, data in sources.items()},
            **{f"Tests/{module}Tests/{name}": data for name, data in tests.items()}})
        try:
            simulator = create_simulator(environment["runtimeBuild"])
            status, code = build_and_test(work, module, simulator, folder)
        except (*TOOL_ERRORS, StopIteration, IndexError) as error:
            print(f"{folder.name}: {error!r}", file=sys.stderr)
        finally:
            if simulator:
                delete_simulator(simulator, folder)
    write_json(folder / "run.json", {
        "schemaVersion": 2, "taskId": manifest["id"], "taskRevision": manifest["revision"],
        "environmentId": environment_id, "environment": environment,
        "status": status, "exitCode": code})


def write_json(path, value):
    trial.write_file(path, (json.dumps(value, indent=2) + "\n").encode())


def new_folder(home):
    """Create the next evaluation folder. Earlier ones are never replaced."""
    number = 1
    while True:
        try:
            folder = home / f"evaluation-{number}"
            folder.mkdir(mode=0o700)
            return folder
        except FileExistsError:
            number += 1


def evaluate(path, home):
    """Evaluate the trial recorded in home and return the new evaluation folder.

    Raises grade.Unusable, before building anything, if the trial cannot be evaluated here.
    """
    manifest = grade.read_task(path)
    task, home = pathlib.Path(path).absolute().parent, pathlib.Path(home).absolute()
    record = read_trial(home, manifest)
    starter, tests, reference = (
        read_files(task / manifest[name]) for name in ("starter", "grader", "reference"))
    module_name(tests)
    candidate = apply_patch(starter, read_patch(home / "candidate.patch"), manifest["editable"],
                            record.get("candidateDigest"))
    environment = read_environment(manifest)
    if environment != record.get("environment"):
        raise grade.Unusable(f"this toolchain is not the trial's: {json.dumps(environment)} here, "
                             f"{json.dumps(record.get('environment'))} in trial.json")
    # Taken from what is tested below, since the task's files could change during the builds.
    grader_digest, reference_digest = digest(tests), digest(reference)
    folder = new_folder(home)
    started = trial.now()
    # The control goes first, so candidate code has not run on this machine yet.
    for name, sources in (("control", reference), ("candidate", candidate)):
        record_run(folder / name, manifest, sources, tests, record["environmentId"], environment)
    write_json(folder / "evaluation.json", {
        "schemaVersion": 1,
        "trialId": record["trialId"],
        "startedAt": started,
        "candidateDigest": record["candidateDigest"],
        "graderDigest": grader_digest,
        "referenceDigest": reference_digest,
        # Not grade.grade, which would read task.json again after candidate code has run.
        "verdict": grade.adjudicate(manifest, folder / "candidate", folder / "control"),
    })
    return folder


def stop(number, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description="Build, test and grade one collected trial.")
    parser.add_argument("task", help="task manifest, from a trusted checkout")
    parser.add_argument("trial", help="the trial's directory, holding trial.json")
    args = parser.parse_args()
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, stop)
    try:
        folder = evaluate(args.task, args.trial)
    except grade.Unusable as error:
        parser.error(str(error))
    except KeyboardInterrupt:
        print("stopped before a verdict", file=sys.stderr)
        return 3
    verdict = json.loads((folder / "evaluation.json").read_text("utf-8"))["verdict"]
    print(json.dumps(verdict, indent=2))
    print(f"recorded in {folder}", file=sys.stderr)
    return grade.exit_code(verdict)


if __name__ == "__main__":
    sys.exit(main())
