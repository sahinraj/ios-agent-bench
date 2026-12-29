"""Offline tests for the scorer. records.py builds the synthetic plan and records."""
import contextlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "scorer")]

import records  # noqa: E402
import score  # noqa: E402
import grade  # noqa: E402  (score adds grader/ to the path)
from records import digest, make_evaluation, make_plan, make_trial, planned  # noqa: E402


class ScoreCase(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = pathlib.Path(scratch.name).resolve()
        self.runs = self.scratch / "runs"
        self.runs.mkdir()

    def add(self, trial_id, *outcomes, **fields):
        """Record a collected trial with one evaluation per outcome."""
        records.write(self.runs / trial_id, make_trial(self.plan, trial_id, **fields),
                      *(make_evaluation(self.plan, trial_id, o) for o in outcomes))

    def score(self, *folders):
        path = self.scratch / "plan.json"
        path.write_text(json.dumps(self.plan))
        return score.score(path, folders or [self.runs])

    def rewrite(self, name, change):
        """Change one recorded JSON file in place."""
        path = self.runs / name
        value = json.loads(path.read_text())
        change(value)
        path.write_text(json.dumps(value))

    @contextlib.contextmanager
    def unreadable(self, name, mode):
        path = self.runs / name
        path.chmod(mode)
        try:
            yield
        finally:
            path.chmod(0o700)  # Otherwise the scratch folder cannot be removed.

    def reset(self):
        shutil.rmtree(self.runs)
        self.runs.mkdir()

    def assertBlocked(self, report, code, trial_id="a1"):
        """The evidence is reported as a problem and no score is given."""
        self.assertEqual(report["status"], "incomplete")
        self.assertIn((code, trial_id), [(i["code"], i["trialId"]) for i in report["issues"]],
                      report["issues"])
        for condition in report["conditions"].values():
            self.assertIsNone(condition["score"])
            self.assertIsNone(condition["sensitivityScore"])
        self.assertIsNone(report["comparison"]["difference"])
        self.assertIsNone(report["comparison"]["sensitivityDifference"])


# What the runner records when it stops before it measures anything.
NEVER_MEASURED = {"elapsedSeconds": None, "tokens": None, "candidateDigest": None}


class Scores(ScoreCase):
    def test_tasks_weigh_the_same_whatever_their_number_of_attempts(self):
        self.plan = make_plan(planned("a1", "alpha"), planned("b1", "beta"),
                              planned("b2", "beta"), planned("b3", "beta"))
        self.add("a1", "passed")
        for trial_id in ("b1", "b2", "b3"):
            self.add(trial_id, "test-failure")
        self.assertEqual(self.score()["conditions"]["baseline"]["score"], 0.5)

    def test_every_eligible_failure_counts(self):
        cases = {
            "test-failure": {}, "build-failure": {}, "timeout": {},
            "agent-timeout": {"status": "failed", "stop_reason": "wall-limit"},
            "token-limit": {"status": "failed", "stop_reason": "token-limit"},
            "agent-error": {"status": "failed", "stop_reason": "agent-error"},
            "background-process": {"status": "failed", "stop_reason": "background-process"},
            "policy-violation": {"status": "failed", "violations": ["starter/X: is not editable"]},
        }
        self.plan = make_plan(planned("a1"), planned("a2"))
        for outcome, fields in cases.items():
            with self.subTest(outcome):
                self.reset()
                self.add("a1", "passed")
                self.add("a2", *([] if fields else [outcome]), **fields)
                report = self.score()
                self.assertEqual(report["status"], "complete", report["issues"])
                cell = report["tasks"][0]["conditions"]["baseline"]
                self.assertEqual(cell, {
                    "planned": 2, "eligible": 2, "passed": 1, "failed": 1, "excluded": 0,
                    "unresolved": 0, "outcomes": {"passed": 1, outcome: 1},
                    "rate": 0.5, "sensitivityRate": 0.5})
                self.assertEqual(report["trials"][1]["outcome"], outcome)
                self.assertTrue(report["trials"][1]["reason"])

    def test_infrastructure_exclusions_only_lower_the_sensitivity_score(self):
        self.plan = make_plan(planned("a1"), planned("a2"), planned("a3"))
        self.add("a1", "passed")
        self.add("a2", "infrastructure-failure")
        self.add("a3", "infrastructure-failure")
        report = self.score()
        baseline = report["conditions"]["baseline"]
        self.assertEqual(report["status"], "complete", report["issues"])
        self.assertEqual((baseline["score"], baseline["sensitivityScore"]), (1.0, 0.333333))
        self.assertEqual(baseline["counts"]["excluded"], 2)
        self.assertEqual(baseline["counts"]["outcomes"], {
            "infrastructure-failure": 2, "passed": 1})

    def test_no_eligible_attempt_gives_null_instead_of_zero(self):
        self.plan = make_plan(planned("a1"))
        self.add("a1", "infrastructure-failure")
        report = self.score()
        self.assertEqual(report["status"], "complete")
        cell = report["tasks"][0]["conditions"]["baseline"]
        self.assertIsNone(cell["rate"])
        self.assertEqual(cell["sensitivityRate"], 0.0)
        baseline = report["conditions"]["baseline"]
        self.assertIsNone(baseline["score"])
        self.assertEqual(baseline["sensitivityScore"], 0.0)
        self.assertEqual(baseline["tasksWithoutRate"], ["alpha"])

    def test_paired_difference_uses_only_tasks_with_both_conditions(self):
        self.plan = make_plan(
            planned("a1"), planned("a2"), planned("a3", condition="intervention"),
            planned("b1", "beta"), planned("b2", "beta", "intervention"),
            planned("c1", "gamma"))
        for trial_id, outcome in (("a1", "passed"), ("a2", "test-failure"), ("a3", "passed"),
                                  ("b1", "passed"), ("b2", "infrastructure-failure"),
                                  ("c1", "test-failure")):
            self.add(trial_id, outcome)
        report = self.score()
        self.assertEqual(report["status"], "complete", report["issues"])
        self.assertEqual(report["conditions"]["baseline"]["score"], 0.5)
        self.assertEqual(report["conditions"]["intervention"]["score"], 1.0)
        self.assertEqual(report["comparison"], {
            "direction": "intervention minus baseline", "difference": 0.5,
            # With b2 as a failure, beta falls by 1 and alpha rises by a half.
            "sensitivityDifference": -0.25, "pairedTasks": 1,
            "missingPairs": [
                {"taskId": "beta", "conditionsWithoutRate": ["intervention"]},
                {"taskId": "gamma", "conditionsWithoutRate": ["intervention"]}]})
        self.assertEqual([t["difference"] for t in report["tasks"]], [0.5, None, None])

    def test_no_pair_at_all_gives_a_null_difference(self):
        self.plan = make_plan(planned("a1"))
        self.add("a1", "passed")
        self.assertIsNone(self.score()["comparison"]["difference"])

    def test_costs_keep_currencies_apart_and_unknowns_null(self):
        self.plan = make_plan(planned("a1"), planned("a2"), planned("a3"),
                              planned("b1", condition="intervention"))
        self.add("a1", "passed", cost={"amount": "0.10", "currency": "USD"})
        self.add("a2", "passed", cost={"amount": "0.2", "currency": "USD"})
        self.add("a3", "passed", cost={"amount": "5", "currency": "EUR"})
        self.add("b1", "passed", cost={"amount": "0", "currency": "USD"})
        report = self.score()
        self.assertEqual(report["conditions"]["baseline"]["cost"], {
            "total": {"EUR": "5", "USD": "0.30"}, "known": {"EUR": "5", "USD": "0.30"},
            "unknownTrials": 0})
        self.assertEqual(report["conditions"]["intervention"]["cost"]["total"], {"USD": "0"})
        self.rewrite("a2/trial.json", lambda t: t.update(cost=None))
        report = self.score()
        self.assertEqual(report["conditions"]["baseline"]["cost"], {
            "total": None, "known": {"EUR": "5", "USD": "0.10"}, "unknownTrials": 1})
        self.assertIsNone(report["trials"][1]["cost"])


class Retries(ScoreCase):
    def test_passing_retry_does_not_replace_the_failed_attempt(self):
        self.plan = make_plan(planned("a1", retries=["a1-retry"]))
        self.add("a1", "test-failure")
        self.add("a1-retry", "passed")
        report = self.score()
        self.assertEqual(report["status"], "complete", report["issues"])
        self.assertEqual(report["conditions"]["baseline"]["score"], 0.0)
        self.assertEqual(report["conditions"]["baseline"]["counts"]["planned"], 1)
        attempt = report["trials"][0]
        self.assertEqual((attempt["trialId"], attempt["result"]), ("a1", "failed"))
        self.assertEqual([(r["trialId"], r["result"]) for r in attempt["retries"]],
                         [("a1-retry", "passed")])

    def test_unused_retry_id_is_not_missing(self):
        self.plan = make_plan(planned("a1", retries=["a1-retry"]))
        self.add("a1", "passed")
        report = self.score()
        self.assertEqual((report["status"], report["trials"][0]["retries"]), ("complete", []))

    def test_retry_does_not_stand_in_for_a_missing_attempt(self):
        self.plan = make_plan(planned("a1", retries=["a1-retry"]))
        self.add("a1-retry", "passed")
        self.assertBlocked(self.score(), "missing-record")

    def assertPrimaryUnchanged(self, code, points=0.0):
        """The retry's problem is reported, but only as a diagnostic."""
        report = self.score()
        self.assertEqual((report["status"], report["issues"]), ("complete", []))
        self.assertEqual(report["conditions"]["baseline"]["score"], points)
        self.assertEqual(report["conditions"]["baseline"]["counts"]["planned"], 1)
        self.assertEqual({(i["code"], i["trialId"]) for i in report["retryIssues"]},
                         {(code, "a1-retry")})
        self.assertEqual(report["trials"][0]["retries"][0]["result"], "unresolved")

    def test_unresolved_retry_leaves_the_primary_score_unchanged(self):
        self.plan = make_plan(planned("a1", retries=["a1-retry"]))
        for outcomes, fields, code in (
                (["invalid"], {}, "invalid-evidence"), ([], {}, "missing-record"),
                (["passed", "test-failure"], {}, "conflicting-evaluations"),
                ([], {"status": "invalid", "stop_reason": "cancelled"}, "cancelled"),
                ([], {"status": "invalid", "stop_reason": "infrastructure-error"},
                 "unconfirmed-exclusion"),
                (["passed"], {"model": "other"}, "mismatch")):
            with self.subTest(code):
                self.reset()
                self.add("a1", "test-failure")
                self.add("a1-retry", *outcomes, **fields)
                self.assertPrimaryUnchanged(code)
        shutil.rmtree(self.runs / "a1-retry")
        records.write(self.runs / "a1-retry")
        self.assertPrimaryUnchanged("missing-record")

    def test_two_records_of_one_retry_leave_the_primary_score_unchanged(self):
        self.plan = make_plan(planned("a1", retries=["a1-retry"]))
        self.add("a1", "passed")
        self.add("a1-retry", "passed")
        other = self.scratch / "other"
        other.mkdir()
        shutil.copytree(self.runs / "a1-retry", other / "a1-retry")
        report = self.score(self.runs, other)
        self.assertEqual((report["status"], report["conditions"]["baseline"]["score"]),
                         ("complete", 1.0))
        self.assertEqual([i["code"] for i in report["retryIssues"]], ["duplicate-trial"])

    def test_retry_environment_does_not_affect_the_primary_score(self):
        self.plan = make_plan(planned("a1", retries=["a1-retry"]))
        self.add("a1", "test-failure")
        self.add("a1-retry", status="failed", stop_reason="wall-limit",
                 environment={**records.ENVIRONMENT, "xcodeBuild": "17F999"})
        report = self.score()
        self.assertEqual((report["status"], report["conditions"]["baseline"]["score"]),
                         ("complete", 0.0))

    def test_retry_does_not_replace_an_excluded_attempt(self):
        self.plan = make_plan(planned("a1", retries=["a1-retry"]))
        self.add("a1", "infrastructure-failure")
        self.add("a1-retry", "passed")
        report = self.score()
        baseline = report["conditions"]["baseline"]
        self.assertEqual((report["status"], baseline["score"]), ("complete", None))
        self.assertEqual((baseline["counts"]["excluded"], baseline["counts"]["eligible"]), (1, 0))

    def test_retry_holding_the_primary_attempts_evidence_blocks(self):
        self.plan = make_plan(planned("a1", retries=["a1-retry"]))
        for name in ("trial.json", "evaluation-1/evaluation.json"):
            with self.subTest(name):
                self.reset()
                self.add("a1", "passed")
                self.add("a1-retry", "test-failure")
                self.rewrite(f"a1-retry/{name}", lambda value: value.update(trialId="a1"))
                self.assertBlocked(self.score(), "duplicate-trial")

    def test_retry_evaluation_that_is_not_a_numbered_folder_claims_nothing(self):
        """Only a real evaluation folder can say whose evidence it holds."""
        self.plan = make_plan(planned("a1", retries=["a1-retry"]))
        outside = self.scratch / "outside"
        outside.mkdir()
        (outside / "evaluation.json").write_text(json.dumps(make_evaluation(self.plan, "a1")))
        for name, linked in (("evaluation-2", True), ("evaluation-x", True),
                             ("evaluation-02", False)):
            with self.subTest(name):
                self.reset()
                self.add("a1", "test-failure")
                self.add("a1-retry", "passed")
                path = self.runs / "a1-retry" / name
                path.symlink_to(outside) if linked else shutil.copytree(outside, path)
                report = self.score()
                self.assertEqual((report["status"], report["issues"]), ("complete", []))
                self.assertEqual(report["conditions"]["baseline"]["score"], 0.0)
                self.assertEqual([i["code"] for i in report["retryIssues"]],
                                 ["invalid-evidence"] if name == "evaluation-2" else [])

    def test_retry_that_was_not_planned(self):
        self.plan = make_plan(planned("a1"), planned("a2"))
        self.add("a1", "test-failure")
        self.add("a2", "passed")
        self.plan["trials"].pop()
        self.plan["schedule"]["order"].pop()
        report = self.score()
        self.assertBlocked(report, "unplanned-trial", "a2")
        self.assertEqual(report["trials"][0]["result"], "failed")


class Evaluations(ScoreCase):
    def setUp(self):
        super().setUp()
        self.plan = make_plan(planned("a1"))

    def test_unresolved_attempt_withholds_the_rate_of_its_task_only(self):
        self.plan = make_plan(planned("a1"), planned("a2"), planned("b1", "beta"))
        self.add("a1", "invalid")
        self.add("a2", "passed")
        self.add("b1", "passed")
        report = self.score()
        self.assertBlocked(report, "invalid-evidence")
        cells = [task["conditions"]["baseline"] for task in report["tasks"]]
        self.assertEqual([(c["rate"], c["sensitivityRate"]) for c in cells],
                         [(None, None), (1.0, 1.0)])

    def test_linked_evaluation_is_not_followed(self):
        self.add("a1", "passed")
        moved = (self.runs / "a1/evaluation-1").rename(self.scratch / "moved")
        (self.runs / "a1/evaluation-1").symlink_to(moved)
        self.assertBlocked(self.score(), "invalid-evidence")

    def test_agreeing_evaluations_count_once(self):
        self.add("a1", "passed", "passed")
        report = self.score()
        self.assertEqual(report["status"], "complete", report["issues"])
        self.assertEqual(report["conditions"]["baseline"]["counts"]["eligible"], 1)
        self.assertEqual([e["number"] for e in report["trials"][0]["evaluations"]], [1, 2])

    def test_conflicting_evaluations_block_and_stay_in_the_history(self):
        for outcomes in (("test-failure", "passed"), ("passed", "invalid"),
                         ("infrastructure-failure", "passed")):
            with self.subTest(outcomes):
                self.reset()
                self.add("a1", *outcomes)
                report = self.score()
                self.assertBlocked(report, "conflicting-evaluations")
                self.assertEqual([e["outcome"] for e in report["trials"][0]["evaluations"]],
                                 list(outcomes))
                self.assertIsNone(report["tasks"][0]["conditions"]["baseline"]["rate"])

    def test_invalid_verdict_is_neither_a_failure_nor_an_exclusion(self):
        self.add("a1", "invalid")
        report = self.score()
        self.assertBlocked(report, "invalid-evidence")
        counts = report["conditions"]["baseline"]["counts"]
        self.assertEqual((counts["eligible"], counts["excluded"], counts["unresolved"]), (0, 0, 1))

    def add_evaluations(self, *outcomes):
        """Record evaluations in order. None is one stopped before its verdict."""
        self.reset()
        records.write(self.runs / "a1", make_trial(self.plan, "a1"), *(
            outcome and make_evaluation(self.plan, "a1", outcome) for outcome in outcomes))

    def history(self, report):
        return [(e["number"], e["status"], e["outcome"])
                for e in report["trials"][0]["evaluations"]]

    def test_later_evaluation_resolves_an_interrupted_one(self):
        for outcome, points in (("passed", 1.0), ("test-failure", 0.0)):
            with self.subTest(outcome):
                self.add_evaluations(None, None, outcome)
                report = self.score()
                self.assertEqual(report["status"], "complete", report["issues"])
                self.assertEqual(report["conditions"]["baseline"]["score"], points)
                self.assertEqual(self.history(report), [
                    (1, "interrupted", None), (2, "interrupted", None), (3, "completed", outcome)])

    def test_later_evaluation_of_another_candidate_resolves_nothing(self):
        self.add_evaluations(None, "passed")
        self.rewrite("a1/evaluation-2/evaluation.json",
                     lambda e: e.update(candidateDigest=digest("0")))
        self.assertBlocked(self.score(), "mismatch")

    def test_no_usable_evaluation_leaves_the_attempt_unresolved(self):
        for outcomes, history in (((), []), ((None,), [(1, "interrupted", None)])):
            with self.subTest(outcomes):
                self.add_evaluations(*outcomes)
                report = self.score()
                self.assertBlocked(report, "missing-record")
                self.assertEqual(report["trials"][0]["result"], "unresolved")
                self.assertEqual(self.history(report), history)

    def test_interruption_after_the_last_verdict_blocks(self):
        self.add_evaluations("passed", None)
        report = self.score()
        self.assertBlocked(report, "missing-record")
        self.assertEqual(self.history(report), [(1, "completed", "passed"),
                                                (2, "interrupted", None)])

    def test_missing_evaluation_number_blocks(self):
        for removed in (1, 2):
            with self.subTest(removed):
                self.add_evaluations(None, None, "passed")
                shutil.rmtree(self.runs / f"a1/evaluation-{removed}")
                self.assertBlocked(self.score(), "missing-record")

    def test_malformed_verdict_blocks_beside_a_usable_one(self):
        self.add_evaluations("passed", "passed")
        (self.runs / "a1/evaluation-1/evaluation.json").write_text("{")
        report = self.score()
        self.assertBlocked(report, "invalid-evidence")
        self.assertEqual(self.history(report), [(1, "unusable", None),
                                                (2, "completed", "passed")])

    def test_dangling_link_is_not_an_interruption(self):
        self.add_evaluations(None, "passed")
        (self.runs / "a1/evaluation-1/evaluation.json").symlink_to(self.scratch / "nowhere")
        self.assertBlocked(self.score(), "invalid-evidence")

    def test_interruption_does_not_hide_a_conflict(self):
        self.add_evaluations("invalid", None, "passed")
        self.assertBlocked(self.score(), "conflicting-evaluations")

    def test_evaluation_that_does_not_match(self):
        name = "a1/evaluation-1/evaluation.json"
        for field, value in {"trialId": "a2", "candidateDigest": digest("0"),
                             "graderDigest": digest("0"), "referenceDigest": digest("0")}.items():
            with self.subTest(field):
                self.reset()
                self.add("a1", "passed")
                self.rewrite(name, lambda e: e.update({field: value}))
                self.assertBlocked(self.score(), "mismatch")
        for field, value in {"taskId": "beta", "taskRevision": 2, "environmentId": "other",
                             "environment": None}.items():
            with self.subTest(field):
                self.reset()
                self.add("a1", "passed")
                self.rewrite(name, lambda e: e["verdict"].update({field: value}))
                self.assertBlocked(self.score(), "mismatch")

    def test_evaluation_cannot_start_before_its_trial(self):
        # The trial started at 10:00 UTC.
        for started, usable in (("2020-01-01T00:00:00+00:00", False),
                                ("2027-01-05T09:59:59.999+00:00", False),
                                ("2027-01-05T10:30:00+01:00", False),
                                ("2027-01-05T10:00:00+00:00", True),
                                ("2027-01-05T09:30:00-01:00", True)):
            with self.subTest(started):
                self.reset()
                self.add("a1", "passed")
                self.rewrite("a1/evaluation-1/evaluation.json",
                             lambda e: e.update(startedAt=started))
                report = self.score()
                if usable:
                    self.assertEqual(report["status"], "complete", report["issues"])
                else:
                    self.assertBlocked(report, "mismatch")

    @unittest.skipIf(os.geteuid() == 0, "root can read everything")
    def test_unreadable_evaluation_is_not_an_interruption(self):
        """It could hold a different verdict, so a later evaluation does not resolve it."""
        self.add_evaluations("test-failure", "passed")
        with self.unreadable("a1/evaluation-1", 0o000):
            report = self.score()
        self.assertBlocked(report, "invalid-evidence")
        self.assertEqual(self.history(report), [(1, "unusable", None),
                                                (2, "completed", "passed")])

    def test_evaluation_that_contradicts_itself(self):
        name = "a1/evaluation-1/evaluation.json"
        for outcome, change in (
                ("passed", {"eligible": False}), ("passed", {"eligible": 1}),
                ("passed", {"outcome": "won"}), ("passed", {"outcome": []}),
                ("passed", {"tests": {}}), ("passed", {"tests": {"A/b": "skipped"}}),
                ("passed", {"tests": {records.PRIVATE: "passed"}}),
                ("test-failure", {"tests": {"A/b": "passed"}}), ("passed", {"extra": 1}),
                ("passed", {"schemaVersion": 2})):
            with self.subTest(change):
                self.reset()
                self.add("a1", outcome)
                self.rewrite(name, lambda e: e["verdict"].update(change))
                self.assertBlocked(self.score(), "invalid-evidence")

    def test_grader_may_leave_out_the_environment_of_an_excluded_trial(self):
        self.add("a1", "infrastructure-failure")
        self.rewrite("a1/evaluation-1/evaluation.json",
                     lambda e: e["verdict"].update(environment=None, environmentId=None))
        self.assertEqual(self.score()["trials"][0]["result"], "excluded")

    def test_malformed_files(self):
        for name in ("trial.json", "evaluation-1/evaluation.json"):
            for text in ("{", "[]", "null", '{"schemaVersion": NaN}', '{"a": 1, "a": 1}'):
                with self.subTest(name=name, text=text):
                    self.reset()
                    self.add("a1", "passed")
                    (self.runs / "a1" / name).write_text(text)
                    self.assertBlocked(self.score(), "invalid-evidence")


class Trials(ScoreCase):
    def setUp(self):
        super().setUp()
        self.plan = make_plan(planned("a1"))

    def test_missing_trial(self):
        report = self.score()
        self.assertBlocked(report, "missing-record")
        self.assertEqual(report["trials"][0]["result"], "unresolved")
        records.write(self.runs / "a1")  # The runner was killed before writing trial.json.
        self.assertBlocked(self.score(), "missing-record")

    @unittest.skipIf(os.geteuid() == 0, "root can read everything")
    def test_unreadable_trial(self):
        self.plan = make_plan(planned("a1", retries=["a1-retry"]), planned("b1", "beta"))
        for name in ("a1", "a1-retry", "b1"):
            self.add(name, "passed")
        # No access, names without contents, and contents without names.
        for mode in (0o000, 0o400, 0o100):
            with self.subTest(oct(mode)):
                with self.unreadable("a1", mode):
                    report = self.score()
                self.assertBlocked(report, "invalid-evidence")
                self.assertEqual([(i["code"], i["trialId"]) for i in report["issues"]],
                                 [("invalid-evidence", "a1")])
                self.assertEqual([t["result"] for t in report["trials"]], ["unresolved", "passed"])
                self.assertNotIn(str(self.scratch), json.dumps(report))
                with self.unreadable("a1-retry", mode):
                    report = self.score()
                self.assertEqual((report["status"], report["issues"]), ("complete", []))
                self.assertEqual([(i["code"], i["trialId"]) for i in report["retryIssues"]],
                                 [("invalid-evidence", "a1-retry")])

    def test_cancelled_trial_is_not_an_infrastructure_exclusion(self):
        self.add("a1", status="invalid", stop_reason="cancelled")
        report = self.score()
        self.assertBlocked(report, "cancelled")
        self.assertEqual(report["conditions"]["baseline"]["counts"]["excluded"], 0)

    def add_runner_error(self, launched, change=dict, **fields):
        self.reset()
        self.add("a1", status="invalid", stop_reason="infrastructure-error",
                 agentLaunched=launched, **fields)
        path = self.runs / "a1/trial.json"
        path.write_text(json.dumps(change(json.loads(path.read_text()))))

    def test_runner_error_before_the_launch_is_excluded(self):
        self.plan = make_plan(planned("a1"), planned("a2"))
        for environment in (records.ENVIRONMENT, None):
            with self.subTest(environment):
                self.add_runner_error(False, environment=environment, **NEVER_MEASURED)
                self.add("a2", "passed")
                report = self.score()
                baseline = report["conditions"]["baseline"]
                self.assertEqual(report["status"], "complete", report["issues"])
                self.assertEqual((baseline["score"], baseline["sensitivityScore"]), (1.0, 0.5))
                self.assertEqual(baseline["counts"]["outcomes"],
                                 {"infrastructure-error": 1, "passed": 1})

    def test_runner_errors_without_a_confirmed_launch_state(self):
        """Empty usage does not prove that the agent never started."""
        for launched, change, fields in (
                (True, dict, {}), (True, dict, NEVER_MEASURED), (None, dict, NEVER_MEASURED),
                (False, records.version_2, NEVER_MEASURED),
                (False, records.version_2, {**NEVER_MEASURED, "environment": None})):
            with self.subTest(launched=launched, change=change, fields=fields):
                self.add_runner_error(launched, change, **fields)
                report = self.score()
                self.assertBlocked(report, "unconfirmed-exclusion")
                counts = report["conditions"]["baseline"]["counts"]
                self.assertEqual((counts["excluded"], counts["unresolved"]), (0, 1))

    def test_cancelled_before_the_launch_is_not_excluded(self):
        self.add("a1", status="invalid", stop_reason="cancelled", agentLaunched=False,
                 **NEVER_MEASURED)
        self.assertBlocked(self.score(), "cancelled")

    def test_launch_marker_that_contradicts_the_record(self):
        for launched in (False, None, 0, 1, "false"):
            for fields in ({}, {"status": "failed", "stop_reason": "wall-limit"}):
                with self.subTest(launched=launched, fields=fields):
                    self.reset()
                    self.add("a1", *([] if fields else ["passed"]), agentLaunched=launched, **fields)
                    self.assertBlocked(self.score(), "invalid-evidence")
        for launched in (0, 1, "false"):
            with self.subTest(launched=launched):
                self.add_runner_error(launched, **NEVER_MEASURED)
                self.assertBlocked(self.score(), "invalid-evidence")
        for name, value in {"elapsedSeconds": 1.5, "tokens": 0, "candidateDigest": digest("f"),
                            "cost": {"amount": "0", "currency": "USD"},
                            "violations": ["x"]}.items():
            with self.subTest(name):
                self.add_runner_error(False, **{**NEVER_MEASURED, name: value})
                self.assertBlocked(self.score(), "invalid-evidence")

    def test_launch_marker_belongs_to_version_3(self):
        self.add("a1", "passed")
        self.rewrite("a1/trial.json", lambda record: record.pop("agentLaunched"))
        self.assertBlocked(self.score(), "invalid-evidence")
        self.rewrite("a1/trial.json", lambda record: record.update(
            schemaVersion=2, agentLaunched=True))
        self.assertBlocked(self.score(), "invalid-evidence")

    def test_version_2_results_still_count(self):
        for outcomes, fields, result in (
                (["passed"], {}, "passed"), (["test-failure"], {}, "failed"),
                (["infrastructure-failure"], {}, "excluded"),
                ([], {"status": "failed", "stop_reason": "wall-limit"}, "failed")):
            with self.subTest(result=result, fields=fields):
                self.reset()
                records.write(self.runs / "a1",
                              records.version_2(make_trial(self.plan, "a1", **fields)),
                              *(make_evaluation(self.plan, "a1", o) for o in outcomes))
                report = self.score()
                self.assertEqual(report["status"], "complete", report["issues"])
                self.assertEqual(report["trials"][0]["result"], result)

    def test_trial_that_does_not_match_the_plan(self):
        for field, value in {
                "trialId": "a2", "taskId": "beta", "taskRevision": 2, "condition": "intervention",
                "starterDigest": digest("0"), "runnerDigest": digest("0"),
                "skillDigest": digest("0"), "model": "other", "agentBuild": "other",
                "reasoning": "high", "allowedTools": [], "environmentId": "other",
                "limits": {"wallSeconds": 900, "tokens": 30001},
                "startedAt": "2027-01-05T08:59:59.000+00:00"}.items():
            with self.subTest(field):
                self.reset()
                self.add("a1", "passed", **{field: value})
                self.assertBlocked(self.score(), "mismatch")

    def test_true_is_not_revision_one(self):
        self.add("a1", "passed", taskRevision=True)
        self.assertBlocked(self.score(), "mismatch")

    def test_trial_that_contradicts_itself(self):
        failed = {"status": "failed", "stop_reason": "wall-limit"}
        for outcomes, fields in (
                (["passed"], {"stop_reason": "wall-limit"}), (["passed"], {"violations": ["x"]}),
                (["passed"], failed), ([], {"status": "failed"}), ([], {"status": "won"}),
                (["passed"], {"candidateDigest": None}), (["passed"], {"environment": None}),
                (["passed"], {"tokens": -1}), (["passed"], {"elapsedSeconds": True}),
                (["passed"], {"cost": {"amount": 1, "currency": "USD"}}),
                (["passed"], {"schemaVersion": 1}), (["passed"], {"startedAt": "yesterday"}),
                (["passed"], {"extra": 1})):
            with self.subTest(fields):
                self.reset()
                self.add("a1", *outcomes, **fields)
                self.assertBlocked(self.score(), "invalid-evidence")

    def test_duplicate_records(self):
        self.add("a1", "test-failure")
        other = self.scratch / "other"
        shutil.copytree(self.runs / "a1", other / "a1")
        report = self.score(self.runs, other)
        self.assertBlocked(report, "duplicate-trial")
        self.assertEqual(report["conditions"]["baseline"]["counts"]["planned"], 1)
        shutil.copytree(self.runs / "a1", self.runs / "a1-copy")
        report = self.score()
        self.assertBlocked(report, "duplicate-trial")
        self.assertBlocked(report, "unplanned-trial", "a1-copy")

    def test_renamed_folder(self):
        self.add("a1", "passed")
        (self.runs / "a1").rename(self.runs / "renamed")
        self.assertBlocked(self.score(), "mismatch")

    def test_links_are_not_followed(self):
        self.add("a1", "passed")
        moved = (self.runs / "a1").rename(self.scratch / "a1")
        (self.runs / "a1").symlink_to(moved)
        self.assertBlocked(self.score(), "invalid-evidence")
        (self.runs / "a1").unlink()
        moved.rename(self.runs / "a1")
        (self.runs / "link").symlink_to(self.runs / "a1")
        report = self.score()
        self.assertBlocked(report, "unplanned-trial", "link")
        self.assertEqual(report["trials"][0]["result"], "passed")

    def test_same_task_in_two_environments(self):
        self.plan = make_plan(planned("a1"), planned("a2"))
        self.add("a1", "passed")
        environment = {**records.ENVIRONMENT, "xcodeBuild": "17F999"}
        self.add("a2", status="failed", stop_reason="wall-limit", environment=environment)
        self.assertBlocked(self.score(), "mismatch", None)


class Plans(ScoreCase):
    def assertUnusable(self, change, reason):
        self.plan = make_plan(planned("a1", retries=["a1-retry"]), planned("a2"))
        change(self.plan)
        with self.assertRaisesRegex(grade.Unusable, reason):
            self.score()

    def test_unusable_plans(self):
        for change, reason in (
                (lambda p: p.update(schemaVersion=2), "schemaVersion"),
                (lambda p: p.update(extra=1), "exactly these fields"),
                (lambda p: p.update(createdAt="2027-01-05T09:00:00"), "createdAt"),
                (lambda p: p.update(trials=[]), "non-empty"),
                (lambda p: p["agent"].update(model=""), "agent.model"),
                (lambda p: p["conditions"].pop("baseline"), "conditions"),
                (lambda p: p["conditions"]["baseline"].update(skillDigest="x"), "skillDigest"),
                (lambda p: p["tasks"].append(p["tasks"][0]), "duplicate task id alpha"),
                (lambda p: p["tasks"].append({**p["tasks"][0], "id": "beta"}), "at least one"),
                (lambda p: p["tasks"][0].update(revision=True), "revision"),
                (lambda p: p["tasks"][0].update(graderDigest=None), "graderDigest"),
                (lambda p: p["tasks"][0].update(limits={}), "limits"),
                (lambda p: p["trials"][0].update(id="../a1"), "trial id"),
                (lambda p: p["trials"][0].update(condition="control"), "condition"),
                (lambda p: p["trials"][0].update(taskId="beta"), "taskId"),
                (lambda p: p["trials"].append(p["trials"][0]), "duplicate trial id a1"),
                (lambda p: p.pop("schedule"), "exactly these fields"),
                (lambda p: p["schedule"].pop("seed"), "schedule"),
                (lambda p: p["schedule"].update(seed=None), "seed"),
                (lambda p: p["schedule"].update(seed=True), "seed"),
                (lambda p: p["schedule"]["order"].pop(), "order"),
                (lambda p: p["schedule"]["order"].append("a1"), "order"),
                (lambda p: p["schedule"]["order"].append("a1-retry"), "order"),
                (lambda p: p["schedule"].update(order=[["a1"], "a2"]), "order"),
                (lambda p: p["trials"][1].update(id="a1-retry"), "duplicate trial id a1-retry")):
            with self.subTest(reason):
                self.assertUnusable(change, reason)


class Report(ScoreCase):
    def fill(self):
        self.plan = make_plan(
            planned("a1", retries=["a1-r2", "a1-r1"]), planned("a2", condition="intervention"),
            planned("b1", "beta"), planned("b2", "beta", "intervention"))
        self.add("a1", "test-failure", cost={"amount": "0.1", "currency": "USD"})
        self.add("a1-r1", "test-failure")
        self.add("a1-r2", "passed")
        self.add("a2", "passed", "passed")
        self.add("b1", status="failed", violations=[records.PRIVATE])
        self.add("b2", "infrastructure-failure")

    def test_input_order_does_not_change_the_output(self):
        self.fill()
        other = self.scratch / "other"
        other.mkdir()
        for name in ("a2", "b1"):
            (self.runs / name).rename(other / name)
        first = json.dumps(self.score(self.runs, other))
        self.plan["trials"].reverse()
        self.plan["tasks"].reverse()
        self.plan["trials"][-1]["retryIds"].reverse()
        self.plan = dict(reversed(self.plan.items()))
        self.assertEqual(json.dumps(self.score(other, self.runs)), first)
        self.assertEqual(json.loads(first)["status"], "complete")

    def test_seed_and_schedule_are_part_of_the_plan_digest(self):
        self.fill()
        before = self.score()
        self.assertEqual(before["schedule"], {"seed": 7, "order": ["a1", "a2", "b1", "b2"]})
        self.plan["schedule"]["seed"] = 8
        seed = self.score()
        self.plan["schedule"].update(seed=7, order=["a2", "a1", "b1", "b2"])
        order = self.score()
        self.assertEqual(order["schedule"]["order"], ["a2", "a1", "b1", "b2"])
        self.assertEqual(len({r["planDigest"] for r in (before, seed, order)}), 3)
        for report in (seed, order):  # Only the record of the plan differs.
            self.assertEqual({**report, "planDigest": 0, "schedule": 0},
                             {**before, "planDigest": 0, "schedule": 0})

    def test_issues_are_in_a_stable_order(self):
        self.plan = make_plan(planned("a1"))
        for name in ("x3", "x1", "x2"):
            (self.scratch / name / name).mkdir(parents=True)
        report = self.score(*(self.scratch / name for name in ("x3", "x1", "x2")))
        self.assertEqual([i["trialId"] for i in report["issues"]], ["a1", "x1", "x2", "x3"])

    def test_private_text_stays_out(self):
        self.fill()
        self.assertNotIn("private-person", json.dumps(self.score()))
        self.assertNotIn(str(self.scratch), json.dumps(self.score()))
        folder = self.runs / "Private folder name"
        folder.mkdir()
        self.rewrite("a2/trial.json", lambda t: t.update(stopReason=records.PRIVATE))
        report = json.dumps(self.score())
        self.assertNotIn("rivate", report)
        self.assertNotIn(str(self.scratch), report)

    def test_command(self):
        self.fill()
        self.score()  # Writes plan.json.

        def run(*args):
            return subprocess.run([sys.executable, str(ROOT / "scorer/score.py"), *map(str, args)],
                                  capture_output=True, text=True)
        plan = self.scratch / "plan.json"
        done = run(plan, self.runs)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), self.score())
        self.assertEqual(done.stdout, run(plan, self.runs).stdout)
        shutil.rmtree(self.runs / "b2")
        done = run(plan, self.runs)
        self.assertEqual((done.returncode, json.loads(done.stdout)["status"]), (3, "incomplete"))
        self.assertEqual(run(plan, self.scratch / "nowhere").returncode, 2)
        plan.write_text("{")
        done = run(plan, self.runs)
        self.assertEqual((done.returncode, done.stdout), (2, ""))


if __name__ == "__main__":
    unittest.main()
