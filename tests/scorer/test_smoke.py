"""Take a fake agent's trials through the real runner and grader code to a report.

Xcode is tests/grader/fake_xcode.py, so this also runs on Linux.
"""
import datetime
import hashlib
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scorer"), str(ROOT / "tests/grader")]

import score  # noqa: E402
import evaluate  # noqa: E402  (score adds grader/ and runner/ to the path)
import test_evaluate  # noqa: E402
import trial  # noqa: E402
import validate  # noqa: E402

SKILL = "sha256:" + "1" * 64
USAGE = 'print(\'usage: {"tokens": 1200, "cost": {"amount": "0.0125", "currency": "USD"}}\');'


class Smoke(test_evaluate.EvaluateCase):
    def attempt(self, trial_id, condition, code):
        config = {**test_evaluate.CONFIG, "condition": condition,
                  "skillDigest": SKILL if condition == "intervention" else None}
        record = trial.run_trial(self.task / "task.json", config, [sys.executable, "-c", code],
                                 self.scratch / "runs", trial_id=trial_id)
        if record["status"] == "collected":
            evaluate.evaluate(self.task / "task.json", self.scratch / "runs" / trial_id)

    def test_runner_and_grader_records_become_a_score(self):
        manifest = json.loads((self.task / "task.json").read_text())
        runner = (ROOT / "runner/trial.py").read_bytes()
        trials = {"base-1": "baseline", "base-2": "baseline",
                  "skill-1": "intervention", "skill-2": "intervention"}
        plan = self.scratch / "plan.json"
        plan.write_text(json.dumps({
            "schemaVersion": 1, "id": "fake-agent-smoke",
            "createdAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "runnerDigest": "sha256:" + hashlib.sha256(runner).hexdigest(),
            "agent": {name: test_evaluate.CONFIG[name] for name in score.AGENT_FIELDS},
            "conditions": {"baseline": {"skillDigest": None},
                           "intervention": {"skillDigest": SKILL}},
            "tasks": [{
                "id": manifest["id"], "revision": manifest["revision"],
                "starterDigest": manifest["starterDigest"],
                "graderDigest": validate.starter_digest(self.task / "grader"),
                "referenceDigest": validate.starter_digest(self.task / "reference"),
                "limits": manifest["limits"]}],
            "trials": [{"id": trial_id, "taskId": manifest["id"], "condition": condition,
                        "retryIds": []} for trial_id, condition in trials.items()],
            "schedule": {"seed": 7, "order": list(trials)}}))
        fix = f"open('starter/Selection.swift', 'w').write({test_evaluate.REFERENCE!r})"
        self.attempt("base-1", "baseline", "")
        self.attempt("base-2", "baseline", "open('starter/Extra.swift', 'w').write('// extra')")
        self.attempt("skill-1", "intervention", USAGE + fix)
        self.attempt("skill-2", "intervention",
                     "open('starter/Selection.swift', 'w').write('// BUILD-ERROR')")

        report = score.score(plan, [self.scratch / "runs"])
        self.assertEqual(report["status"], "complete", report["issues"])
        self.assertEqual({t["trialId"]: t["outcome"] for t in report["trials"]}, {
            "base-1": "test-failure", "base-2": "policy-violation",
            "skill-1": "passed", "skill-2": "build-failure"})
        self.assertEqual(report["conditions"]["baseline"]["score"], 0.0)
        self.assertEqual(report["conditions"]["intervention"]["score"], 0.5)
        self.assertEqual(report["comparison"]["difference"], 0.5)
        self.assertEqual(report["conditions"]["intervention"]["cost"], {
            "total": None, "known": {"USD": "0.0125"}, "unknownTrials": 1})
        self.assertNotIn(str(self.scratch), json.dumps(report))
