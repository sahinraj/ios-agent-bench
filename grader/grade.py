"""Decide a trial's outcome from structured test results, using only the standard library.

    python3 grader/grade.py tasks/list-identity/task.json CANDIDATE_RUN CONTROL_RUN

A run directory holds run.json and, once tests finish, results.json from
`xcrun xcresulttool get test-results tests`. The control run is the reference
solution graded in the same environment. grader/README.md explains the outcomes.
"""
import argparse
import json
import os
import pathlib
import re
import sys

TEST_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]*/[A-Za-z_][A-Za-z0-9_]*")
STATUSES = ("tests-finished", "build-failed", "timed-out", "infrastructure-error")
RUN_FIELDS = {"schemaVersion", "taskId", "taskRevision", "environmentId", "status", "exitCode"}
# How a run that produced a definite, unsuccessful result counts against a candidate.
FAILURES = {"build-failed": "build-failure", "timed-out": "timeout"}


class Unusable(Exception):
    """Evidence or task metadata that cannot support any verdict."""


def unique_fields(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate field")
    return dict(pairs)


def refuse_constant(name):
    raise ValueError(f"{name} is not valid JSON")


def read_json(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise Unusable(f"{path.name} is not a regular file")
    try:
        return json.loads(path.read_text("utf-8"), object_pairs_hook=unique_fields,
                          parse_constant=refuse_constant)
    except FileNotFoundError:
        raise Unusable(f"{path.name} is missing") from None
    except (OSError, ValueError, RecursionError):
        raise Unusable(f"{path.name} is not valid JSON") from None


def is_integer(value):
    return type(value) is int  # bool is a subclass of int


def read_task(path):
    task = read_json(pathlib.Path(path))
    if not isinstance(task, dict):
        raise Unusable("task manifest must be an object")
    if not isinstance(task.get("id"), str) or not is_integer(task.get("revision")):
        raise Unusable("task manifest needs an id and an integer revision")
    tests = task.get("requiredTests")
    if (not isinstance(tests, list) or not tests
            or not all(isinstance(t, str) and TEST_ID.fullmatch(t) for t in tests)
            or len(set(tests)) != len(tests)):
        raise Unusable("requiredTests must list unique Suite/testName IDs")
    return task


def read_run(folder, task):
    run = read_json(folder / "run.json")
    if not isinstance(run, dict) or set(run) != RUN_FIELDS:
        raise Unusable(f"run.json must have exactly these fields: {', '.join(sorted(RUN_FIELDS))}")
    if not is_integer(run["schemaVersion"]) or run["schemaVersion"] != 1:
        raise Unusable("run.json schemaVersion must be 1")
    if run["taskId"] != task["id"]:
        raise Unusable("run.json taskId does not match the task")
    if not is_integer(run["taskRevision"]) or run["taskRevision"] != task["revision"]:
        raise Unusable("run.json taskRevision does not match the task")
    if not isinstance(run["environmentId"], str) or not run["environmentId"].strip():
        raise Unusable("run.json environmentId must be a non-empty string")
    if run["status"] not in STATUSES:
        raise Unusable(f"run.json status must be one of: {', '.join(STATUSES)}")
    finished = run["status"] == "tests-finished"
    if finished != is_integer(run["exitCode"]) or not (finished or run["exitCode"] is None):
        raise Unusable("run.json exitCode must be an integer when tests finished, otherwise null")
    return run


def children(node):
    nodes = node.get("children", [])
    if not isinstance(nodes, list) or not all(isinstance(n, dict) for n in nodes):
        raise Unusable("results.json has a malformed test tree")
    return nodes


def nested_results(node):
    """Every result recorded for a test case, including each retry, argument and device."""
    yield node.get("result")
    for child in children(node):
        # Notes such as attachments carry no result of their own.
        if "result" in child or "children" in child:
            yield from nested_results(child)


def read_results(path):
    """Return ([(test ID, state)], whether every enclosing suite passed)."""
    report = read_json(path)
    if not isinstance(report, dict) or "testNodes" not in report:
        raise Unusable("results.json has no testNodes")
    cases, containers_passed = [], True
    pending = children({"children": report["testNodes"]})
    while pending:
        node = pending.pop()
        if node.get("nodeType") != "Test Case":
            containers_passed = containers_passed and node.get("result") == "Passed"
            pending.extend(children(node))
            continue
        name = node.get("nodeIdentifier")
        name = name.removesuffix("()") if isinstance(name, str) else ""
        results = list(nested_results(node))
        if "Failed" in results:
            state = "failed"
        elif "Skipped" in results:
            state = "skipped"
        else:
            state = "passed" if all(r == "Passed" for r in results) else "unknown"
        cases.append((name, state))
    return cases, containers_passed


def judge_tests(folder, run, required):
    """Return (outcome, reasons, state of each required test) for a finished test run."""
    cases, containers_passed = read_results(folder / "results.json")
    states = dict.fromkeys(required, "missing")
    if not cases:
        return "invalid", ["no tests ran"], states
    problems, seen = [], set()
    for name, state in sorted(cases):
        if not TEST_ID.fullmatch(name):
            problems.append("an entry has no valid test ID, which an early exit can cause")
        elif name not in states:
            problems.append(f"unexpected test {name}")
        elif name in seen:
            problems.append(f"{name} was reported more than once")
        else:
            states[name] = state
        seen.add(name)

    failed = any(state == "failed" for _, state in cases)
    if failed == (run["exitCode"] == 0):
        problems.append("the exit code contradicts the test results")
    if not failed and not containers_passed:
        problems.append("a suite result contradicts its tests")

    failures = [f"{name} failed" for name in required if states[name] == "failed"]
    wording = {"missing": "did not run", "skipped": "was skipped", "unknown": "has no usable result"}
    incomplete = [f"{name} {wording[states[name]]}" for name in required if states[name] in wording]
    if problems:
        return "invalid", problems + failures + incomplete, states
    if failures:
        return "test-failure", failures + incomplete, states
    return ("invalid" if incomplete else "passed"), incomplete, states


def judge_run(folder, run, required):
    """Judge one run on its own, before comparing it with the control."""
    if run["status"] == "tests-finished":
        return judge_tests(folder, run, required)
    states = dict.fromkeys(required, "missing")
    # A timeout can leave a partial report behind. The other two stop before any test starts.
    # lexists also sees a link whose target is missing.
    if run["status"] != "timed-out" and os.path.lexists(folder / "results.json"):
        return "invalid", [f"results exist although the status is {run['status']}"], states
    return FAILURES.get(run["status"], run["status"]), [f"run status is {run['status']}"], states


def grade(task_path, candidate_path, control_path):
    """Return the verdict. Raises Unusable only when the task manifest itself is unusable."""
    task = read_task(task_path)
    runs, judged = {}, {}
    for label, path in (("candidate", candidate_path), ("control", control_path)):
        folder = pathlib.Path(path)
        try:
            runs[label] = read_run(folder, task)
            judged[label] = judge_run(folder, runs[label], task["requiredTests"])
        except Unusable as error:
            judged[label] = "invalid", [str(error)], dict.fromkeys(task["requiredTests"], "missing")

    outcome, reasons, states = judged["candidate"]
    control, control_reasons, _ = judged["control"]
    reasons = [f"candidate: {r}" for r in reasons] + [f"control: {r}" for r in control_reasons]
    if len(runs) == 2 and runs["candidate"]["environmentId"] != runs["control"]["environmentId"]:
        outcome = "invalid"
        reasons.append("candidate and control ran in different environments")
    elif control == "invalid":
        outcome = "invalid"
    elif control != "passed":
        outcome = "infrastructure-failure"
    elif outcome == "infrastructure-error":
        outcome = "invalid"
        reasons.append("the control passed, so the infrastructure error is unconfirmed")

    eligible = {"invalid": None, "infrastructure-failure": False}.get(outcome, True)
    return {
        "schemaVersion": 1,
        "taskId": task["id"],
        "taskRevision": task["revision"],
        "environmentId": runs["candidate"]["environmentId"] if "candidate" in runs else None,
        "outcome": outcome,
        "eligible": eligible,
        "reasons": reasons,
        "tests": states,
    }


def main():
    parser = argparse.ArgumentParser(description="Decide a trial's outcome from structured results.")
    parser.add_argument("task", help="task manifest, from a trusted checkout")
    parser.add_argument("candidate", help="directory with the candidate's run.json and results.json")
    parser.add_argument("control", help="the same for the reference solution")
    args = parser.parse_args()
    try:
        verdict = grade(args.task, args.candidate, args.control)
    except Unusable as error:
        parser.error(str(error))
    print(json.dumps(verdict, indent=2))
    if verdict["outcome"] == "passed":
        return 0
    return 1 if verdict["eligible"] else 3


if __name__ == "__main__":
    sys.exit(main())
