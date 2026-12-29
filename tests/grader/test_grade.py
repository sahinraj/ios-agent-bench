"""Offline result validation tests. Run: python3 -m unittest discover -s tests/grader"""
import copy
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/grader/fixtures"
TASK = ROOT / "tasks/list-identity"
sys.path.insert(0, str(ROOT / "grader"))

import grade  # noqa: E402

REQUIRED = json.loads((TASK / "task.json").read_text())["requiredTests"]


class GraderCase(unittest.TestCase):
    """Each test changes one thing in a copy of a passing candidate and control."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = pathlib.Path(scratch.name)
        self.task = self.scratch / "list-identity/task.json"
        self.candidate = self.scratch / "candidate"
        self.control = self.scratch / "control"
        shutil.copytree(TASK, self.task.parent)
        shutil.copytree(FIXTURES / "reference", self.candidate)
        shutil.copytree(FIXTURES / "reference", self.control)

    def grade(self):
        return grade.grade(self.task, self.candidate, self.control)

    def set_run(self, folder, **fields):
        path = folder / "run.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))

    def set_environment(self, *folders, **fields):
        for folder in folders:
            run = json.loads((folder / "run.json").read_text())
            self.set_run(folder, environment={**run["environment"], **fields})

    def set_simulator(self, version):
        """Run both on another simulator and have Xcode's reports agree."""
        self.set_environment(self.candidate, self.control, runtimeVersion=version)
        for folder in (self.candidate, self.control):
            self.edit_results(lambda r: r["devices"][0].update(osVersion=version), folder)

    def set_task(self, **fields):
        self.task.write_text(json.dumps({**json.loads(self.task.read_text()), **fields}))

    def edit_results(self, change, folder=None):
        path = (folder or self.candidate) / "results.json"
        results = json.loads(path.read_text())
        change(results)
        path.write_text(json.dumps(results))

    def edit_cases(self, change, folder=None):
        """Pass the suite's list of test cases to change()."""
        self.edit_results(lambda r: change(suite(r)["children"]), folder)

    def stop(self, folder, status):
        """Record a run that ended before test results existed."""
        self.set_run(folder, status=status, exitCode=None)
        (folder / "results.json").unlink()

    def use_starter(self, folder):
        shutil.rmtree(folder)
        shutil.copytree(FIXTURES / "starter", folder)

    def assertOutcome(self, outcome, eligible, reason=""):
        verdict = self.grade()
        self.assertEqual((verdict["outcome"], verdict["eligible"]), (outcome, eligible), verdict)
        self.assertTrue(any(reason in r for r in verdict["reasons"]) or not reason, verdict)
        return verdict

    def assertInvalid(self, reason):
        return self.assertOutcome("invalid", None, reason)


def suite(results):
    return results["testNodes"][0]["children"][0]["children"][0]


class Scored(GraderCase):
    def test_success(self):
        verdict = self.assertOutcome("passed", True)
        self.assertEqual(verdict["tests"], {test: "passed" for test in REQUIRED})
        self.assertEqual(verdict["reasons"], [])

    def test_notes_on_a_passing_test_are_harmless(self):
        note = {"nodeType": "Attachment", "name": "Screenshot"}
        self.edit_cases(lambda cases: cases[0].update(children=[note]))
        self.assertOutcome("passed", True)

    def test_notes_with_an_empty_list_of_children_are_harmless(self):
        note = {"nodeType": "Attachment", "name": "Screenshot", "children": []}
        self.edit_cases(lambda cases: cases[0].update(children=[{**note, "children": [note]}]))
        self.assertOutcome("passed", True)

    def test_every_kind_of_note_may_lack_a_result(self):
        for name in ("Failure Message", "Source Code Reference", "Attachment", "Expression",
                     "Test Value", "Runtime Warning", "Skip Message", "Expected Failure"):
            for fields in ({}, {"children": []}):
                with self.subTest(name, fields=fields):
                    note = {"nodeType": name, "name": "x", **fields}
                    self.edit_cases(lambda cases: cases[0].update(children=[note]))
                    self.assertOutcome("passed", True)

    def test_failure_nested_in_a_note_still_counts(self):
        attempt = {"nodeType": "Repetition", "name": "First Run", "result": "Failed"}
        note = {"nodeType": "Attachment", "name": "Screenshot", "children": [attempt]}
        self.set_run(self.candidate, exitCode=65)
        self.edit_cases(lambda cases: cases[0].update(children=[note]))
        self.assertOutcome("test-failure", True, "testDeletionAndReinsertion failed")

    def test_failure(self):
        self.use_starter(self.candidate)
        verdict = self.assertOutcome("test-failure", True, "SelectionTests/testReorder failed")
        self.assertEqual(verdict["tests"], {test: "failed" for test in REQUIRED})

    def test_one_failure_among_passes(self):
        self.set_run(self.candidate, exitCode=65)
        self.edit_cases(lambda cases: cases[0].update(result="Failed"))
        self.assertOutcome("test-failure", True, "testDeletionAndReinsertion failed")

    def test_retry_does_not_erase_a_failure(self):
        attempts = [{"nodeType": "Repetition", "name": "First Run", "result": "Failed"},
                    {"nodeType": "Repetition", "name": "Retry 1", "result": "Passed"}]
        self.set_run(self.candidate, exitCode=65)
        self.edit_cases(lambda cases: cases[0].update(children=attempts))
        self.assertOutcome("test-failure", True, "testDeletionAndReinsertion failed")

    def test_failure_counts_even_when_another_test_is_skipped(self):
        def change(cases):
            cases[0]["result"] = "Failed"
            cases[1]["result"] = "Skipped"
        self.set_run(self.candidate, exitCode=65)
        self.edit_cases(change)
        self.assertOutcome("test-failure", True, "testDeletionAndReinsertion failed")

    def test_build_failure(self):
        self.stop(self.candidate, "build-failed")
        self.assertOutcome("build-failure", True)

    def test_timeout(self):
        self.stop(self.candidate, "timed-out")
        self.assertOutcome("timeout", True)

    def test_timeout_ignores_partial_results(self):
        self.set_run(self.candidate, status="timed-out", exitCode=None)
        self.assertOutcome("timeout", True)


class ExecutionEvidence(GraderCase):
    def test_zero_tests(self):
        self.edit_cases(lambda cases: cases.clear())
        self.assertInvalid("no tests ran")

    def test_empty_report(self):
        self.edit_results(lambda results: results.update(testNodes=[]))
        self.assertInvalid("no tests ran")

    def test_every_required_test_must_run(self):
        for index in range(len(REQUIRED)):
            with self.subTest(index=index):
                shutil.copy(FIXTURES / "reference/results.json", self.candidate)
                self.edit_cases(lambda cases: cases.pop(index))
                verdict = self.assertInvalid("did not run")
                self.assertEqual(list(verdict["tests"].values()).count("missing"), 1)

    def test_skip(self):
        self.edit_cases(lambda cases: cases[0].update(result="Skipped"))
        self.assertInvalid("testDeletionAndReinsertion was skipped")

    def test_other_results_are_not_passes(self):
        for result in ("Expected Failure", "unknown", "", None, 1):
            with self.subTest(result=result):
                self.edit_cases(lambda cases: cases[0].update(result=result))
                self.assertInvalid("no usable result")

    def test_missing_results_are_not_passes(self):
        for child in ({"nodeType": "Attachment", "result": None},
                      {"nodeType": "Repetition", "result": None}, {"nodeType": "Repetition"},
                      *({"nodeType": name, "children": nested}
                        for name in ("Repetition", "Arguments", "Device", "Test Case Run",
                                     "Test Plan Configuration", "Something New", None)
                        for nested in ([], [{"nodeType": "Failure Message", "name": "x"}]))):
            with self.subTest(child=child):
                self.edit_cases(lambda cases: cases[0].update(children=[child]))
                self.assertInvalid("no usable result")
        self.edit_cases(lambda cases: (cases[0].pop("children"), cases[0].pop("result")))
        self.assertInvalid("no usable result")

    def test_skipped_attempt_inside_a_pass(self):
        attempt = [{"nodeType": "Repetition", "name": "Retry 1", "result": "Skipped"}]
        self.edit_cases(lambda cases: cases[0].update(children=attempt))
        self.assertInvalid("was skipped")

    def test_wrong_id(self):
        self.edit_cases(lambda cases: cases[2].update(nodeIdentifier="SelectionTests/testOther()"))
        verdict = self.assertInvalid("unexpected test SelectionTests/testOther")
        self.assertIn("candidate: SelectionTests/testReorder did not run", verdict["reasons"])

    def test_same_test_name_in_another_suite(self):
        self.edit_cases(lambda cases: cases[2].update(nodeIdentifier="FakeTests/testReorder()"))
        self.assertInvalid("unexpected test FakeTests/testReorder")

    def test_extra_test(self):
        extra = {"nodeType": "Test Case", "nodeIdentifier": "SelectionTests/testExtra()",
                 "result": "Passed"}
        self.edit_cases(lambda cases: cases.append(extra))
        self.assertInvalid("unexpected test SelectionTests/testExtra")

    def test_duplicate_id(self):
        self.edit_cases(lambda cases: cases.append(copy.deepcopy(cases[0])))
        self.assertInvalid("reported more than once")

    def test_unprintable_id_is_not_echoed(self):
        self.edit_cases(lambda cases: cases[2].update(nodeIdentifier="/Users/someone/\n::error::"))
        self.assertNotIn("someone", json.dumps(self.assertInvalid("no valid test ID")))


class ContradictoryEvidence(GraderCase):
    def test_passes_with_a_failing_exit_code(self):
        self.set_run(self.candidate, exitCode=65)
        self.assertInvalid("exit code")

    def test_failures_with_a_clean_exit_code(self):
        self.use_starter(self.candidate)
        self.set_run(self.candidate, exitCode=0)
        self.assertInvalid("exit code")

    def test_failed_suite_with_passing_tests(self):
        self.edit_results(lambda results: suite(results).update(result="Failed"))
        self.assertInvalid("contradicts")

    def test_results_after_a_failed_build(self):
        self.set_run(self.candidate, status="build-failed", exitCode=None)
        self.assertInvalid("results exist")

    def test_dangling_results_link_after_a_failed_build(self):
        self.stop(self.candidate, "build-failed")
        (self.candidate / "results.json").symlink_to(self.scratch / "missing")
        self.assertInvalid("results exist")


class UnreadableEvidence(GraderCase):
    def test_missing_files(self):
        for name in ("results.json", "run.json"):
            with self.subTest(name=name):
                shutil.rmtree(self.candidate)
                shutil.copytree(FIXTURES / "reference", self.candidate)
                (self.candidate / name).unlink()
                self.assertInvalid(f"candidate: {name} is missing")

    def test_truncated_results(self):
        path = self.candidate / "results.json"
        path.write_text(path.read_text()[:-40])
        self.assertInvalid("candidate: results.json is not valid JSON")

    def test_other_unreadable_results(self):
        for text in ("", "[]", "{}", '{"testNodes": {}}', '{"testNodes": [1]}',
                     '{"testNodes": [], "testNodes": []}', "[" * 200000, "\udcff"):
            with self.subTest(text=text[:40]):
                (self.candidate / "results.json").write_text(text, errors="surrogateescape")
                self.assertInvalid("candidate: results.json")

    def test_linked_results(self):
        path = self.candidate / "results.json"
        path.unlink()
        path.symlink_to(FIXTURES / "reference/results.json")
        self.assertInvalid("results.json is not a regular file")

    def test_non_standard_numbers(self):
        for name in ("results.json", "run.json"):
            for number in ("NaN", "Infinity", "-Infinity"):
                with self.subTest(name=name, number=number):
                    shutil.copy(FIXTURES / "reference" / name, self.candidate)
                    path = self.candidate / name
                    path.write_text(path.read_text().replace("{", '{"extra": %s,' % number, 1))
                    self.assertInvalid(f"candidate: {name} is not valid JSON")

    def test_malformed_run_record(self):
        for field, value in (("schemaVersion", 3), ("schemaVersion", True), ("schemaVersion", "2"), ("status", "passed"),
                             ("status", []), ("exitCode", None), ("exitCode", False),
                             ("environmentId", ""), ("note", "extra")):
            with self.subTest(field=field, value=value):
                shutil.copy(FIXTURES / "reference/run.json", self.candidate)
                self.set_run(self.candidate, **{field: value})
                self.assertInvalid("candidate: run.json")

    def test_version_1_record_explains_what_is_missing(self):
        path = self.candidate / "run.json"
        run = json.loads(path.read_text())
        del run["environment"]
        path.write_text(json.dumps({**run, "schemaVersion": 1}))
        self.assertInvalid("candidate: run.json schemaVersion 1 has no environment evidence")
        # Relabelling an old record does not make it a version 2 record.
        path.write_text(json.dumps(run))
        self.assertInvalid("candidate: run.json must have exactly these fields")

    def test_unknown_status_cannot_become_the_outcome(self):
        self.stop(self.candidate, "passed")
        self.assertInvalid("candidate: run.json status")

    def test_run_for_another_task(self):
        for field, value in (("taskId", "other"), ("taskRevision", 2), ("taskRevision", True)):
            for folder in (self.candidate, self.control):
                with self.subTest(field=field, folder=folder.name):
                    self.set_run(folder, **{field: value})
                    self.assertInvalid(f"{folder.name}: run.json {field}")
                    shutil.copy(FIXTURES / "reference/run.json", folder)


class ControlRun(GraderCase):
    """The reference solution, run in the same environment, shows whose fault a failure is."""

    def test_broken_control_excludes_the_trial(self):
        for status in ("build-failed", "timed-out", "infrastructure-error"):
            with self.subTest(status=status):
                shutil.rmtree(self.control)
                shutil.copytree(FIXTURES / "reference", self.control)
                self.stop(self.control, status)
                self.assertOutcome("infrastructure-failure", False, "control")

    def test_failing_control_excludes_a_failing_candidate(self):
        self.use_starter(self.candidate)
        self.use_starter(self.control)
        self.assertOutcome("infrastructure-failure", False, "control: SelectionTests/testReorder failed")

    def test_broken_control_explains_a_candidate_without_results(self):
        self.stop(self.control, "infrastructure-error")
        self.edit_cases(lambda cases: cases.clear())
        self.assertOutcome("infrastructure-failure", False, "candidate: no tests ran")

    def test_infrastructure_error_needs_a_broken_control(self):
        self.stop(self.candidate, "infrastructure-error")
        self.assertInvalid("control passed")

    def test_unreadable_control_never_excludes_a_trial(self):
        self.use_starter(self.candidate)
        (self.control / "results.json").write_text("{")
        self.assertInvalid("control: results.json")

    def test_control_that_ran_no_tests(self):
        self.edit_cases(lambda cases: cases.clear(), self.control)
        self.assertInvalid("control: no tests ran")

    def test_control_from_another_environment(self):
        self.set_run(self.control, environmentId="other")
        self.assertInvalid("different environments")


class Environment(GraderCase):
    """The task names the SDK and simulator that its results are valid for."""

    def test_newer_sdk_is_allowed(self):
        for version in ("26.0", "26.0.1", "26.10", "27.0"):
            with self.subTest(version=version):
                self.set_environment(self.candidate, self.control, sdkVersion=version)
                self.assertOutcome("passed", True)

    def test_older_sdk_is_not_scored(self):
        self.set_task(minimumSDK="26.4")
        for version in ("26.2", "26.3.9", "18.5"):
            with self.subTest(version=version):
                self.set_environment(self.candidate, self.control, sdkVersion=version)
                self.assertOutcome("infrastructure-failure", False,
                                   f"SDK {version} is older than the task's minimum, 26.4")

    def test_versions_compare_as_numbers(self):
        self.set_task(minimumSDK="26.10")
        self.set_environment(self.candidate, self.control, sdkVersion="26.9")
        self.assertOutcome("infrastructure-failure", False, "SDK 26.9 is older")

    def test_another_simulator_is_not_scored(self):
        for version in ("26.5", "26.1", "27.2", "26.20"):
            with self.subTest(version=version):
                self.set_simulator(version)
                self.assertOutcome("infrastructure-failure", False,
                                   f"simulator {version} is not the task's, 26.2")

    def test_simulator_patch_release_is_allowed(self):
        self.set_simulator("26.2.1")
        self.assertOutcome("passed", True)

    def test_wrong_environment_never_scores_a_failure(self):
        self.use_starter(self.candidate)
        self.set_simulator("26.5")
        self.assertOutcome("infrastructure-failure", False, "simulator 26.5")
        self.stop(self.candidate, "build-failed")
        self.assertOutcome("infrastructure-failure", False, "simulator 26.5")

    def test_report_from_another_simulator(self):
        for device in ({"osVersion": "26.5", "platform": "iOS Simulator"},
                       {"osVersion": "26.2", "platform": "iOS"},
                       {"platform": "iOS Simulator"}, {"osVersion": 26.2}, "iPhone"):
            with self.subTest(device=device):
                shutil.copy(FIXTURES / "reference/results.json", self.candidate)
                self.edit_results(lambda results: results["devices"].append(device))
                self.assertInvalid("candidate: results.json is not from the recorded simulator")

    def test_wrong_environment_does_not_hide_unusable_evidence(self):
        for folder in (self.candidate, self.control):
            with self.subTest(folder=folder.name):
                self.set_simulator("26.5")
                self.edit_results(lambda r: r["devices"][0].update(osVersion="26.2"), folder)
                verdict = self.assertInvalid(
                    f"{folder.name}: results.json is not from the recorded simulator")
                self.assertIn("simulator 26.5 is not the task's, 26.2", verdict["reasons"])

    def test_wrong_environment_does_not_hide_a_contradictory_exit_code(self):
        self.set_simulator("26.5")
        self.set_run(self.candidate, exitCode=65)
        self.assertInvalid("exit code contradicts")

    def test_wrong_sdk_does_not_hide_unusable_evidence(self):
        self.set_environment(self.candidate, self.control, sdkVersion="18.0")
        self.edit_results(lambda r: r["devices"][0].update(osVersion="26.5"))
        self.assertInvalid("candidate: results.json is not from the recorded simulator")

    def test_report_without_a_device(self):
        for devices in ([], None, {}, 1):
            with self.subTest(devices=devices):
                self.edit_results(lambda results: results.update(devices=devices))
                self.assertInvalid("results.json is not from the recorded simulator")

    def test_candidate_and_control_details_must_match(self):
        for field in ("xcodeBuild", "sdkVersion", "runtimeBuild", "swiftVersion", "architecture"):
            with self.subTest(field=field):
                shutil.copy(FIXTURES / "reference/run.json", self.control)
                self.set_environment(self.control, **{field: "26.4"})
                self.assertInvalid("different environments")

    def test_malformed_environment(self):
        good = json.loads((self.candidate / "run.json").read_text())["environment"]
        for environment in (None, [], {}, {**good, "extra": "1"}, {**good, "xcodeBuild": " "},
                            {**good, "architecture": None}, {**good, "sdkVersion": 26.5},
                            {**good, "sdkVersion": "26"}, {**good, "runtimeVersion": "iOS 26.2"},
                            {**good, "runtimeVersion": "26.2\n"}, {**good, "sdkVersion": "٢٦.5"}):
            with self.subTest(environment=environment):
                self.set_run(self.candidate, environment=environment)
                self.assertInvalid("candidate: run.json environment")

    def test_verdict_records_the_environment(self):
        run = json.loads((self.candidate / "run.json").read_text())
        self.assertEqual(self.grade()["environment"], run["environment"])


class RecordedFixtures(unittest.TestCase):
    """fixtures/README.md lists these verdicts, so they can be checked by hand."""

    def assertVerdict(self, candidate, control, outcome, eligible, reasons):
        verdict = grade.grade(TASK / "task.json", FIXTURES / candidate, FIXTURES / control)
        self.assertEqual(
            (verdict["outcome"], verdict["eligible"], verdict["reasons"]),
            (outcome, eligible, reasons))

    def test_valid_trial_passes(self):
        self.assertVerdict("reference", "reference", "passed", True, [])

    def test_version_1_record_is_invalid(self):
        self.assertVerdict("version-1", "reference", "invalid", None, [
            "candidate: run.json schemaVersion 1 has no environment evidence. Record the run "
            "again as version 2, which requires an environment object"])

    def test_contradictory_simulator_is_invalid(self):
        self.assertVerdict("contradictory-simulator", "wrong-simulator", "invalid", None, [
            "candidate: results.json is not from the recorded simulator",
            "simulator 26.5 is not the task's, 26.2"])

    def test_consistent_wrong_simulator_is_excluded(self):
        self.assertVerdict("wrong-simulator", "wrong-simulator", "infrastructure-failure", False, [
            "simulator 26.5 is not the task's, 26.2"])


class CommandLine(GraderCase):
    def run_cli(self):
        return subprocess.run(
            [sys.executable, str(ROOT / "grader/grade.py"), str(self.task),
             str(self.candidate), str(self.control)],
            capture_output=True, text=True, timeout=30)

    def test_exit_codes(self):
        self.assertEqual(self.run_cli().returncode, 0)
        self.use_starter(self.candidate)
        result = self.run_cli()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout), self.grade())
        shutil.rmtree(self.candidate)
        self.assertEqual(self.run_cli().returncode, 3)

    def test_unusable_task(self):
        for tests in ([], None, REQUIRED + REQUIRED[:1], ["testReorder"], [1]):
            with self.subTest(tests=tests):
                self.set_task(requiredTests=tests)
                result = self.run_cli()
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn("requiredTests", result.stderr)

    def test_task_must_pass_the_manifest_validator(self):
        self.set_task(schemaVersion=2)
        result = self.run_cli()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("schemaVersion", result.stderr)

    def test_verdict_leaves_out_failure_text(self):
        self.use_starter(self.candidate)
        self.assertNotIn("XCTAssertEqual", self.run_cli().stdout)


if __name__ == "__main__":
    unittest.main()
