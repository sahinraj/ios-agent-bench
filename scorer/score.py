"""Combine a run plan and its recorded trials into one report, using only the standard library.

    python3 scorer/score.py plan.json runs

It reads trial.json and evaluation.json and never runs candidate code. README.md
describes the plan, how each attempt counts and what makes a report incomplete.
"""
import argparse
import collections
import datetime
import hashlib
import json
import pathlib
import re
import sys
from decimal import Decimal
from fractions import Fraction

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "grader"), str(ROOT / "runner")]

import grade  # noqa: E402
import trial  # noqa: E402

CONDITIONS = ("baseline", "intervention")
AGENT_FIELDS = ("agentBuild", "model", "reasoning", "allowedTools", "environmentId")
PLAN_FIELDS = {"schemaVersion", "id", "createdAt", "runnerDigest", "agent", "conditions",
               "tasks", "trials", "schedule"}
TASK_FIELDS = {"id", "revision", "starterDigest", "graderDigest", "referenceDigest", "limits"}
TRIAL_FIELDS = {"id", "taskId", "condition", "retryIds"}
RECORD_FIELDS = {"schemaVersion", "trialId", "startedAt", "taskId", "taskRevision",
                 "starterDigest", *trial.CONFIG, "environment", "system", "runnerDigest",
                 "limits", "elapsedSeconds", "tokens", "cost", "candidateDigest", "violations",
                 "stopReason", "status"}
RECORD_VERSIONS = {2: RECORD_FIELDS, 3: RECORD_FIELDS | {"agentLaunched"}}
EVALUATION_FIELDS = {"schemaVersion", "trialId", "startedAt", "candidateDigest", "graderDigest",
                     "referenceDigest", "verdict"}
VERDICT_FIELDS = {"schemaVersion", "taskId", "taskRevision", "environmentId", "environment",
                  "outcome", "eligible", "reasons", "tests"}
# The runner's reasons for a failed attempt, and what the report calls them.
STOPPED = {"wall-limit": "agent-timeout", "token-limit": "token-limit",
           "agent-error": "agent-error", "background-process": "background-process",
           "completed": "policy-violation"}
ELIGIBLE = {"passed": True, "test-failure": True, "build-failure": True, "timeout": True,
            "infrastructure-failure": False, "invalid": None}
TEST_STATES = {"passed", "failed", "skipped", "missing", "unknown"}


class Problem(Exception):
    """Evidence that leaves an attempt without a result. The text is always our own wording."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code, self.detail = code, detail


def require(condition, detail, code="invalid-evidence"):
    if not condition:
        raise Problem(code, detail)


def canonical(value):
    """Text that differs for 1, 1.0 and true, which Python calls equal."""
    return json.dumps(value, sort_keys=True)


def same(first, second):
    return canonical(first) == canonical(second)


def matches(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def is_count(value, least=0):
    return grade.is_integer(value) and value >= least


def instant(value):
    """Return an aware datetime, or None if value is not one."""
    try:
        moment = datetime.datetime.fromisoformat(re.sub("Z$", "+00:00", value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


# The plan

def check_plan(plan):
    """Raise grade.Unusable unless the plan is complete and consistent."""
    def need(condition, detail):
        if not condition:
            raise grade.Unusable("plan: " + detail)

    def fields(value, wanted, name):
        need(type(value) is dict and set(value) == set(wanted),
             f"{name} needs exactly these fields: {', '.join(sorted(wanted))}")

    def items(name):
        need(type(plan[name]) is list and plan[name], f"{name} must be a non-empty list")
        return plan[name]

    fields(plan, PLAN_FIELDS, "the file")
    need(same(plan["schemaVersion"], 1), "schemaVersion must be 1")
    need(matches(trial.TRIAL_ID, plan["id"]), "id must use letters, digits, hyphens and underscores")
    need(instant(plan["createdAt"]), "createdAt must be an ISO 8601 time with a UTC offset")
    need(matches(trial.DIGEST, plan["runnerDigest"]), "runnerDigest must be a sha256 digest")
    fields(plan["agent"], AGENT_FIELDS, "agent")
    for name in AGENT_FIELDS:
        need(trial.CONFIG[name](plan["agent"][name]), f"agent.{name} is not usable")
    fields(plan["conditions"], CONDITIONS, "conditions")
    for name in CONDITIONS:
        fields(plan["conditions"][name], {"skillDigest"}, name)
        need(trial.CONFIG["skillDigest"](plan["conditions"][name]["skillDigest"]),
             f"{name}.skillDigest must be a sha256 digest or null")

    tasks = set()
    for task in items("tasks"):
        fields(task, TASK_FIELDS, "each task")
        need(matches(trial.TRIAL_ID, task["id"]), "a task id is not usable")
        need(task["id"] not in tasks, f"duplicate task id {task['id']}")
        tasks.add(task["id"])
        need(is_count(task["revision"], 1), f"{task['id']}: revision must be a positive integer")
        for name in ("starterDigest", "graderDigest", "referenceDigest"):
            need(matches(trial.DIGEST, task[name]), f"{task['id']}: {name} must be a sha256 digest")
        fields(task["limits"], {"wallSeconds", "tokens"}, f"{task['id']}: limits")
        need(all(is_count(limit, 1) for limit in task["limits"].values()),
             f"{task['id']}: limits must be positive integers")

    used, planned_tasks = set(), set()
    for entry in items("trials"):
        fields(entry, TRIAL_FIELDS, "each trial")
        need(type(entry["retryIds"]) is list, "retryIds must be a list")
        for trial_id in (entry["id"], *entry["retryIds"]):
            need(matches(trial.TRIAL_ID, trial_id), "a trial id is not usable")
            need(trial_id not in used, f"duplicate trial id {trial_id}")
            used.add(trial_id)
        need(type(entry["taskId"]) is str and entry["taskId"] in tasks,
             f"{entry['id']}: taskId is not in tasks")
        need(entry["condition"] in CONDITIONS, f"{entry['id']}: unknown condition")
        planned_tasks.add(entry["taskId"])
    need(tasks == planned_tasks, "every task needs at least one trial")

    fields(plan["schedule"], {"seed", "order"}, "schedule")
    seed, order = plan["schedule"]["seed"], plan["schedule"]["order"]
    need(is_count(seed), "schedule.seed must be a whole number, zero or more")
    need(type(order) is list and all(type(trial_id) is str for trial_id in order)
         and sorted(order) == sorted(entry["id"] for entry in plan["trials"]),
         "schedule.order must list every planned trial once, without retries")


def read_plan(path):
    plan = grade.read_json(pathlib.Path(path))
    check_plan(plan)
    # The order of these lists has no meaning, so it must not change the report.
    # schedule.order is the one that does, so it stays as written.
    plan["tasks"].sort(key=lambda task: task["id"])
    plan["trials"].sort(key=lambda entry: entry["id"])
    for entry in plan["trials"]:
        entry["retryIds"].sort()
    return plan


# One trial

def present(path):
    """Whether anything has this name. Raises OSError if the folder does not let us see."""
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def read_record(path):
    try:
        return grade.read_json(path)
    except grade.Unusable as error:
        raise Problem("invalid-evidence" if present(path) else "missing-record",
                      str(error)) from None


def is_environment(value):
    return (type(value) is dict and set(value) == grade.ENVIRONMENT_FIELDS
            and all(trial.is_text(item) for item in value.values()))


def is_cost(value):
    if value is None:
        return True
    try:
        trial.Usage().check_cost(value)
    except (ValueError, TypeError, KeyError):
        return False
    return True


def check_trial(record, trial_id, plan, entry, task):
    """Raise Problem unless trial.json is well formed and is the trial that was planned."""
    version = record.get("schemaVersion") if type(record) is dict else None
    require(grade.is_integer(version) and version in RECORD_VERSIONS,
            "trial.json schemaVersion must be 2 or 3")
    require(set(record) == RECORD_VERSIONS[version], "trial.json does not have the runner's fields")
    expected = {
        "trialId": trial_id, "taskId": task["id"], "taskRevision": task["revision"],
        "starterDigest": task["starterDigest"], "limits": task["limits"],
        "condition": entry["condition"], "runnerDigest": plan["runnerDigest"],
        **plan["agent"], **plan["conditions"][entry["condition"]]}
    for name, value in expected.items():
        require(same(record[name], value), f"trial.json {name} does not match the plan", "mismatch")
    started = instant(record["startedAt"])
    require(started, "trial.json startedAt is not usable")
    require(started >= instant(plan["createdAt"]), "the trial started before the plan was created",
            "mismatch")
    require(record["tokens"] is None or is_count(record["tokens"]), "trial.json tokens is not usable")
    elapsed = record["elapsedSeconds"]
    require(elapsed is None or type(elapsed) in (int, float) and 0 <= elapsed < float("inf"),
            "trial.json elapsedSeconds is not usable")
    require(is_cost(record["cost"]), "trial.json cost is not usable")
    require(type(record["violations"]) is list, "trial.json violations is not usable")

    status, reason = record["status"], record["stopReason"]
    violations = bool(record["violations"])
    if status == "collected":
        consistent = reason == "completed" and not violations
    elif status == "failed":
        consistent = type(reason) is str and reason in STOPPED and (
            reason != "completed" or violations)
    else:
        consistent = status == "invalid" and reason in ("infrastructure-error", "cancelled")
    require(consistent, "trial.json status contradicts its stopReason or violations")
    if status != "invalid":
        require(is_environment(record["environment"]) and elapsed is not None
                and matches(trial.DIGEST, record["candidateDigest"]),
                "trial.json status contradicts its missing evidence")
    if version == 3:
        launched = record["agentLaunched"]
        require(launched is None or type(launched) is bool, "trial.json agentLaunched is not usable")
        ran = violations or any(record[name] is not None for name in
                                ("elapsedSeconds", "tokens", "cost", "candidateDigest"))
        require(launched is True or not ran,
                "trial.json agentLaunched contradicts its evidence of a run")


def check_evaluation(evaluation, record, task):
    """Raise Problem unless evaluation.json is well formed and belongs to this trial."""
    require(type(evaluation) is dict and same(evaluation.get("schemaVersion"), 1),
            "evaluation.json schemaVersion must be 1")
    require(set(evaluation) == EVALUATION_FIELDS, "evaluation.json does not have the grader's fields")
    verdict = evaluation["verdict"]
    require(type(verdict) is dict and set(verdict) == VERDICT_FIELDS
            and same(verdict["schemaVersion"], 1), "the verdict does not have the grader's fields")
    for name in ("trialId", "candidateDigest"):
        require(same(evaluation[name], record[name]),
                f"evaluation.json {name} does not match trial.json", "mismatch")
    for name in ("graderDigest", "referenceDigest"):
        require(same(evaluation[name], task[name]),
                f"evaluation.json {name} does not match the plan", "mismatch")
    for name, value in (("taskId", task["id"]), ("taskRevision", task["revision"])):
        require(same(verdict[name], value), f"the verdict's {name} does not match the plan",
                "mismatch")
    started = instant(evaluation["startedAt"])
    require(started, "evaluation.json startedAt is not usable")
    require(started >= instant(record["startedAt"]), "the evaluation started before its trial",
            "mismatch")

    outcome, tests = verdict["outcome"], verdict["tests"]
    require(type(outcome) is str and outcome in ELIGIBLE
            and same(verdict["eligible"], ELIGIBLE[outcome]),
            "the verdict's outcome and eligible contradict each other")
    require(type(tests) is dict and tests and all(
        grade.TEST_ID.fullmatch(name) and type(state) is str and state in TEST_STATES
        for name, state in tests.items()), "the verdict's tests are not usable")
    if outcome == "passed":
        require(set(tests.values()) == {"passed"}, "the verdict passed without every test passing")
    if outcome == "test-failure":
        require("failed" in tests.values(), "the verdict is a test failure without a failed test")
    for name in ("environmentId", "environment"):
        # The grader leaves these out when the candidate's own evidence was unusable.
        absent = verdict[name] is None and outcome in ("invalid", "infrastructure-failure")
        require(absent or same(verdict[name], record[name]),
                f"the verdict's {name} does not match trial.json", "mismatch")


def is_plain_folder(path):
    return path.is_dir() and not path.is_symlink()


def find_evaluations(folder):
    """Return {number: path} for the names the evaluator uses, whatever they turn out to be."""
    numbers = ((re.fullmatch(r"evaluation-([1-9][0-9]{0,5})", path.name), path)
               for path in folder.iterdir())
    return {int(number[1]): path for number, path in numbers if number}


def read_evaluations(folder, record, task):
    """Return (history, problems). The history keeps every evaluation, usable or not."""
    found = find_evaluations(folder)
    history, problems = [], []
    if found and max(found) != len(found):
        problems.append(("missing-record", "an earlier evaluation was removed"))
    for number, path in sorted(found.items()):
        item = {"number": number, "status": "unusable", "outcome": None, "startedAt": None,
                "testsNotPassed": []}
        history.append(item)
        try:
            require(is_plain_folder(path), "is not a plain folder")
            if not present(path / "evaluation.json"):
                item["status"] = "interrupted"  # The evaluator writes the verdict last.
                continue
            evaluation = grade.read_json(path / "evaluation.json")
            check_evaluation(evaluation, record, task)
        except Problem as problem:
            problems.append((problem.code, f"evaluation {number}: {problem.detail}"))
            continue
        except grade.Unusable as error:
            problems.append(("invalid-evidence", f"evaluation {number}: {error}"))
            continue
        except OSError:
            problems.append(("invalid-evidence", f"evaluation {number}: cannot be read"))
            continue
        verdict = evaluation["verdict"]
        # The verdict's reasons can name tests the candidate chose, so they are not copied.
        item.update(status="completed", outcome=verdict["outcome"],
                    startedAt=evaluation["startedAt"],
                    testsNotPassed=sorted(
                        name for name, state in verdict["tests"].items() if state != "passed"))
    return history, problems


def classify(record, history):
    """Return (result, outcome, reason) for a trial whose records are all usable."""
    status, stop_reason = record["status"], record["stopReason"]
    if status != "collected":
        require(not history, "a trial that was not collected cannot have an evaluation")
    if stop_reason == "cancelled":
        raise Problem("cancelled", "the attempt was cancelled, so it has no result")
    if stop_reason == "infrastructure-error":
        # An agent that had started could have caused the error. Empty usage fields do not rule
        # that out, and version 2 records do not say.
        require(record.get("agentLaunched") is False,
                "the record does not show that the infrastructure error came before the agent",
                "unconfirmed-exclusion")
        return "excluded", stop_reason, "the runner stopped before the agent launched"
    if status == "failed":
        return "failed", STOPPED[stop_reason], (
            f"the runner's stop reason was {stop_reason}, violations: {len(record['violations'])}")
    completed = [item for item in history if item["status"] == "completed"]
    require(completed, "the trial has no finished evaluation", "missing-record")
    outcomes = sorted({item["outcome"] for item in completed})
    require(len(outcomes) == 1, "evaluations disagree: " + ", ".join(outcomes),
            "conflicting-evaluations")
    outcome = outcomes[0]
    require(outcome != "invalid", "the grader found the evidence invalid")
    require(history[-1] is completed[-1], "the last evaluation was interrupted", "missing-record")
    result = {True: "failed", False: "excluded"}[ELIGIBLE[outcome]]
    count = len(completed)
    return ("passed" if outcome == "passed" else result), outcome, (
        f"{count} evaluation{'s'[:count > 1]} ended as {outcome}")


def judge(trial_id, folders, plan, entry, task):
    """Return (report entry, problems, environment) for one trial ID."""
    item = {"trialId": trial_id, "result": "unresolved", "outcome": None, "reason": None,
            "startedAt": None, "elapsedSeconds": None, "tokens": None, "cost": None,
            "violations": None, "evaluations": []}
    environment = None
    try:
        require(folders, "there is no record of this trial", "missing-record")
        require(len(folders) == 1, "more than one folder claims this trial ID", "duplicate-trial")
        folder = folders[0]
        require(is_plain_folder(folder), "the trial is not a plain folder")
        require(folder.name == trial_id, "the folder is not named after its trial ID", "mismatch")
        record = read_record(folder / "trial.json")
        check_trial(record, trial_id, plan, entry, task)
        item.update({name: record[name] for name in
                     ("startedAt", "elapsedSeconds", "tokens", "cost")},
                    violations=len(record["violations"]))
        item["evaluations"], problems = read_evaluations(folder, record, task)
        if not problems:
            item["result"], item["outcome"], item["reason"] = classify(record, item["evaluations"])
            if item["result"] != "excluded":
                environment = record["environment"]
    except Problem as problem:
        problems = [(problem.code, problem.detail)]
    except OSError:  # Its text would hold a local path.
        problems = [("invalid-evidence", "the trial folder cannot be read")]
    if problems:
        item["reason"] = "; ".join(detail for _, detail in problems)
    return item, problems, environment


# All trials

def claimed_ids(folder):
    """The trial IDs a folder stands for: its name, and any ID in its records."""
    names = {folder.name}
    if is_plain_folder(folder):
        # A linked evaluation could lead outside the trial, so it says nothing about this folder.
        try:
            evaluations = list(filter(is_plain_folder, find_evaluations(folder).values()))
        except OSError:
            evaluations = []
        for path in (folder / "trial.json", *(e / "evaluation.json" for e in evaluations)):
            try:
                names.add(grade.read_json(path)["trialId"])
            except (grade.Unusable, OSError, KeyError, TypeError):
                pass  # Reported when the trial itself is judged.
    return {name for name in names if matches(trial.TRIAL_ID, name)}


def find_trials(directories):
    """Return every trial folder in the given directories."""
    folders = []
    for directory in map(pathlib.Path, directories):
        try:
            folders += [p for p in directory.iterdir() if p.is_symlink() or p.is_dir()]
        except OSError:
            raise grade.Unusable(f"cannot list the trials in {directory}") from None
    return folders


def number(fraction):
    return None if fraction is None else round(float(fraction), 6)


def average(rates):
    rates = [rate for rate in rates if rate is not None]
    return sum(rates) / len(rates) if rates else None


def tally(items):
    """Return the counts for one task and condition, and its exact (rate, sensitivity rate)."""
    results = collections.Counter(item["result"] for item in items)
    passed, excluded = results["passed"], results["excluded"]
    eligible, unresolved = passed + results["failed"], results["unresolved"]
    # An unresolved attempt could still count, so its task has no rate yet.
    rate = Fraction(passed, eligible) if eligible and not unresolved else None
    sensitivity = (Fraction(passed, eligible + excluded)
                   if eligible + excluded and not unresolved else None)
    outcomes = collections.Counter(item["outcome"] for item in items if item["outcome"])
    return {"planned": len(items), "eligible": eligible, "passed": passed,
            "failed": results["failed"], "excluded": excluded, "unresolved": unresolved,
            "outcomes": dict(sorted(outcomes.items())),
            "rate": number(rate), "sensitivityRate": number(sensitivity)}, (rate, sensitivity)


def total_cost(items):
    """Add up costs per currency. One unknown cost makes the total unknown."""
    known = {}
    for cost in (item["cost"] for item in items if item["cost"]):
        known[cost["currency"]] = known.get(cost["currency"], 0) + Decimal(cost["amount"])
    known = {currency: f"{amount:f}" for currency, amount in sorted(known.items())}
    unknown = sum(item["cost"] is None for item in items)
    return {"total": None if unknown else known, "known": known, "unknownTrials": unknown}


def compare(baseline, intervention):
    return None if None in (baseline, intervention) else intervention - baseline


def score(plan_path, directories):
    """Return the report. Raises grade.Unusable if the plan or a directory cannot be read."""
    plan = read_plan(plan_path)
    tasks = {task["id"]: task for task in plan["tasks"]}
    folders = find_trials(directories)
    claims = collections.defaultdict(list)
    for folder in folders:
        for name in claimed_ids(folder):
            claims[name].append(folder)

    # Problems with a retry are only shown. If its records also claim a planned attempt's ID,
    # that attempt has a duplicate, which does count as an issue.
    issues, retry_issues, trials = [], [], []
    environments = collections.defaultdict(set)

    def issue(code, detail, trial_id=None, task_id=None):
        return {"code": code, "trialId": trial_id, "taskId": task_id, "detail": detail}

    def attempt(trial_id, entry):
        task = tasks[entry["taskId"]]
        item, problems, environment = judge(trial_id, claims[trial_id], plan, entry, task)
        primary = trial_id == entry["id"]
        (issues if primary else retry_issues).extend(
            issue(code, detail, trial_id, task["id"]) for code, detail in problems)
        if primary and environment:
            environments[task["id"]].add(canonical(environment))
        return item

    planned = set()
    for entry in plan["trials"]:
        planned.update((entry["id"], *entry["retryIds"]))
        item = attempt(entry["id"], entry)
        # Retries are shown beside the planned attempt and never change its result.
        retries = [attempt(name, entry) for name in entry["retryIds"] if claims[name]]
        trials.append({"taskId": entry["taskId"], "condition": entry["condition"], **item,
                       "retries": retries})
    for folder in folders:
        if folder.name not in planned:
            issues.append(issue("unplanned-trial", "a recorded trial is not in the plan",
                                folder.name if matches(trial.TRIAL_ID, folder.name) else None))
    for task_id, found in environments.items():
        if len(found) > 1:
            issues.append(issue("mismatch", "the task's trials ran in different environments",
                                task_id=task_id))

    complete = not issues
    task_rows, rates, missing_pairs = [], {}, []
    differences, sensitivities = [], []
    for task in plan["tasks"]:
        row = {"taskId": task["id"], "taskRevision": task["revision"], "conditions": {}}
        for condition in CONDITIONS:
            row["conditions"][condition], rates[task["id"], condition] = tally(
                [t for t in trials if (t["taskId"], t["condition"]) == (task["id"], condition)])
        baseline, intervention = (rates[task["id"], condition] for condition in CONDITIONS)
        differences.append(compare(baseline[0], intervention[0]))
        sensitivities.append(compare(baseline[1], intervention[1]))
        row.update(difference=number(differences[-1]),
                   sensitivityDifference=number(sensitivities[-1]))
        task_rows.append(row)
        without = [c for c in CONDITIONS if rates[task["id"], c][0] is None]
        if without:
            missing_pairs.append({"taskId": task["id"], "conditionsWithoutRate": without})

    def headline(values):
        return number(average(values)) if complete else None

    conditions = {}
    for condition in CONDITIONS:
        items = [t for t in trials if t["condition"] == condition]
        by_task = {task_id: rates[task_id, condition] for task_id in tasks}
        counts, _ = tally(items)
        # Attempts pooled over tasks have no rate. Only the average over tasks is a score.
        del counts["rate"], counts["sensitivityRate"]
        conditions[condition] = {
            "score": headline(rate for rate, _ in by_task.values()),
            "sensitivityScore": headline(rate for _, rate in by_task.values()),
            "scoredTasks": sorted(t for t, (rate, _) in by_task.items() if rate is not None),
            "tasksWithoutRate": sorted(t for t, (rate, _) in by_task.items() if rate is None),
            "counts": counts,
            "cost": total_cost(items)}

    return {
        "schemaVersion": 1,
        "status": "complete" if complete else "incomplete",
        "planId": plan["id"],
        "planDigest": "sha256:" + hashlib.sha256(canonical(plan).encode()).hexdigest(),
        "agent": plan["agent"],
        "schedule": plan["schedule"],
        "issues": sorted(issues, key=canonical),
        "retryIssues": sorted(retry_issues, key=canonical),
        "conditions": conditions,
        "comparison": {
            "direction": "intervention minus baseline",
            "difference": headline(differences),
            "sensitivityDifference": headline(sensitivities),
            "pairedTasks": len(tasks) - len(missing_pairs),
            "missingPairs": missing_pairs},
        "tasks": task_rows,
        "trials": trials,
    }


def main():
    parser = argparse.ArgumentParser(description="Combine recorded trials into a pilot report.")
    parser.add_argument("plan", help="run plan, written before the first trial")
    parser.add_argument("runs", nargs="+", help="directory holding one folder per trial")
    args = parser.parse_args()
    try:
        report = score(args.plan, args.runs)
    except grade.Unusable as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "complete" else 3


if __name__ == "__main__":
    sys.exit(main())
