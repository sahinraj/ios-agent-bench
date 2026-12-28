"""Build synthetic run plans and trial records for the scorer's tests."""
import copy
import json

BASE_TIME = "2027-01-05T09:00:00+00:00"
ENVIRONMENT = {"xcodeBuild": "17F113", "sdkVersion": "26.5", "runtimeVersion": "26.2",
               "runtimeBuild": "23C54", "swiftVersion": "6.3", "architecture": "arm64"}
AGENT = {"agentBuild": "fake-agent-1", "model": "none", "reasoning": None,
         "allowedTools": ["edit"], "environmentId": "synthetic"}
# Text that must never reach a report.
PRIVATE = "/Users/private-person/candidate-output"


def digest(character):
    return "sha256:" + character * 64


def planned(trial_id, task="alpha", condition="baseline", retries=()):
    return {"id": trial_id, "taskId": task, "condition": condition, "retryIds": list(retries)}


def make_plan(*trials):
    return {
        "schemaVersion": 1, "id": "synthetic-pilot", "createdAt": BASE_TIME,
        "runnerDigest": digest("a"), "agent": copy.deepcopy(AGENT),
        "conditions": {"baseline": {"skillDigest": None},
                       "intervention": {"skillDigest": digest("b")}},
        "tasks": [{"id": task, "revision": 1, "starterDigest": digest("c"),
                   "graderDigest": digest("d"), "referenceDigest": digest("e"),
                   "limits": {"wallSeconds": 900, "tokens": 30000}}
                  for task in sorted({t["taskId"] for t in trials})],
        "trials": list(trials),
        "schedule": {"seed": 7, "order": [t["id"] for t in trials]}}


def make_trial(plan, trial_id, status="collected", stop_reason="completed", **fields):
    entry = next(t for t in plan["trials"] if trial_id in (t["id"], *t["retryIds"]))
    task = next(t for t in plan["tasks"] if t["id"] == entry["taskId"])
    return {
        "schemaVersion": 3, "trialId": trial_id, "startedAt": "2027-01-05T10:00:00.000+00:00",
        "taskId": task["id"], "taskRevision": task["revision"],
        "starterDigest": task["starterDigest"], "condition": entry["condition"],
        **copy.deepcopy(plan["agent"]), **plan["conditions"][entry["condition"]],
        "environment": dict(ENVIRONMENT), "system": PRIVATE,
        "runnerDigest": plan["runnerDigest"], "limits": dict(task["limits"]),
        "agentLaunched": True, "elapsedSeconds": 12.5, "tokens": 1200, "cost": None, "candidateDigest": digest("f"),
        "violations": [], "stopReason": stop_reason, "status": status, **fields}


def version_2(record):
    """The same trial as the previous runner recorded it."""
    return {**{k: v for k, v in record.items() if k != "agentLaunched"}, "schemaVersion": 2}


def make_evaluation(plan, trial_id, outcome="passed", **fields):
    entry = next(t for t in plan["trials"] if trial_id in (t["id"], *t["retryIds"]))
    task = next(t for t in plan["tasks"] if t["id"] == entry["taskId"])
    state = {"passed": "passed", "test-failure": "failed"}.get(outcome, "missing")
    return {
        "schemaVersion": 1, "trialId": trial_id, "startedAt": "2027-01-05T11:00:00.000+00:00",
        "candidateDigest": digest("f"), "graderDigest": task["graderDigest"],
        "referenceDigest": task["referenceDigest"],
        "verdict": {
            "schemaVersion": 1, "taskId": task["id"], "taskRevision": task["revision"],
            "environmentId": plan["agent"]["environmentId"], "environment": dict(ENVIRONMENT),
            "outcome": outcome,
            "eligible": {"invalid": None, "infrastructure-failure": False}.get(outcome, True),
            "reasons": [PRIVATE], "tests": {"AlphaTests/testOne": state}},
        **fields}


def write(folder, trial=None, *evaluations):
    """Write one trial's folder. An evaluation of None was stopped before its verdict."""
    folder.mkdir(parents=True)
    (folder / "events.jsonl").write_text(PRIVATE)
    (folder / "candidate.patch").write_text(PRIVATE)
    if trial is not None:
        (folder / "trial.json").write_text(json.dumps(trial))
    for number, evaluation in enumerate(evaluations, 1):
        (folder / f"evaluation-{number}").mkdir()
        if evaluation is not None:
            (folder / f"evaluation-{number}/evaluation.json").write_text(json.dumps(evaluation))
