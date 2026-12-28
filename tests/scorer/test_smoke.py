"""Take a fake agent's trials through the real runner and grader code to a report.

Xcode is tests/grader/fake_xcode.py, so this also runs on Linux.
"""
import datetime
import hashlib
import json
import pathlib
import sys
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scorer"), str(ROOT / "tests/grader")]

import records  # noqa: E402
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

    def make_plan(self, trials):
        """Write a run plan for {trial ID: condition} and return its path."""
        manifest = json.loads((self.task / "task.json").read_text())
        runner = (ROOT / "runner/trial.py").read_bytes()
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
        return plan

    def test_runner_and_grader_records_become_a_score(self):
        plan = self.make_plan({"base-1": "baseline", "base-2": "baseline",
                               "skill-1": "intervention", "skill-2": "intervention"})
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

    def test_launch_evidence_reaches_the_score(self):
        fix = f"open('starter/Selection.swift', 'w').write({test_evaluate.REFERENCE!r})"
        plan = self.make_plan({"base-1": "baseline", "base-2": "baseline",
                               "skill-1": "intervention"})
        self.attempt("base-1", "baseline", fix)
        self.attempt("skill-1", "intervention", fix)
        self.set_mode("no-runtime")
        self.attempt("base-2", "baseline", fix)
        report = score.score(plan, [self.scratch / "runs"])
        self.assertEqual(report["status"], "complete", report["issues"])
        baseline = report["conditions"]["baseline"]
        self.assertEqual((baseline["score"], baseline["sensitivityScore"]), (1.0, 0.5))
        self.assertEqual(baseline["counts"]["outcomes"], {"infrastructure-error": 1, "passed": 1})

        # The previous runner recorded the same stop without saying whether the agent had started.
        path = self.scratch / "runs/base-2/trial.json"
        path.write_text(json.dumps(records.version_2(json.loads(path.read_text()))))
        self.assertUnconfirmed(plan, "base-2")

    def test_runner_failure_after_the_launch_stays_unresolved(self):
        def fail(process, *_):
            process.wait()
            raise OSError("lost the agent")

        plan = self.make_plan({"base-1": "baseline"})
        with mock.patch.object(trial, "drive", fail):
            self.attempt("base-1", "baseline", "")
        self.assertUnconfirmed(plan, "base-1")

    def assertUnconfirmed(self, plan, trial_id):
        report = score.score(plan, [self.scratch / "runs"])
        self.assertEqual([(i["code"], i["trialId"]) for i in report["issues"]],
                         [("unconfirmed-exclusion", trial_id)])
        self.assertIsNone(report["conditions"]["baseline"]["score"])

    def test_version_2_trial_is_still_evaluated_and_scored(self):
        plan = self.make_plan({"base-1": "baseline"})
        config = {**test_evaluate.CONFIG, "condition": "baseline", "skillDigest": None}
        code = f"open('starter/Selection.swift', 'w').write({test_evaluate.REFERENCE!r})"
        record = trial.run_trial(self.task / "task.json", config, [sys.executable, "-c", code],
                                 self.scratch / "runs", trial_id="base-1")
        home = self.scratch / "runs/base-1"
        (home / "trial.json").write_text(json.dumps(records.version_2(record)))
        evaluate.evaluate(self.task / "task.json", home)
        report = score.score(plan, [self.scratch / "runs"])
        self.assertEqual(report["status"], "complete", report["issues"])
        self.assertEqual(report["conditions"]["baseline"]["score"], 1.0)
