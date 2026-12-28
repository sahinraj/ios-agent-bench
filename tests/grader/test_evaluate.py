"""Offline tests for the step between the runner and the grader. Xcode is fake_xcode.py."""
import contextlib
import io
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
HERE = ROOT / "tests/grader"
sys.path.insert(0, str(ROOT / "grader"))

import evaluate  # noqa: E402
import grade  # noqa: E402  (evaluate adds runner/ and schema/ to the path)
import trial  # noqa: E402
import validate  # noqa: E402

REFERENCE = (ROOT / "tasks/list-identity/reference/Selection.swift").read_text()
CONFIG = json.loads((ROOT / "tests/runner/config.json").read_text())


class EvaluateCase(unittest.TestCase):
    """Each test runs a real trial with a fake agent, then evaluates what it exported."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = pathlib.Path(scratch.name).resolve()
        self.temp = self.scratch / "temp"
        self.temp.mkdir()
        self.bin = self.scratch / "bin"
        self.bin.mkdir()
        (self.bin / "fixtures-path").write_text(str(HERE / "fixtures"))
        (self.bin / "calls").touch()
        self.set_mode("")
        for name in ("xcodebuild", "xcrun"):
            script = self.bin / name
            script.write_text(f"#!{sys.executable}\n" + (HERE / "fake_xcode.py").read_text())
            script.chmod(0o755)
        self.patch(mock.patch.object(tempfile, "tempdir", str(self.temp)))
        self.patch(mock.patch.dict(
            os.environ, PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}"))
        self.patch(mock.patch("platform.machine", return_value="arm64"))
        self.task = self.scratch / "list-identity"
        shutil.copytree(ROOT / "tasks/list-identity", self.task)
        self.home = self.scratch / "runs/t1"

    def patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_mode(self, words):
        (self.bin / "mode").write_text(words)

    def calls(self, text=""):
        return [c for c in (self.bin / "calls").read_text().splitlines() if text in c]

    def run_trial(self, source=None, code=None):
        """Have the agent write source to Selection.swift, or run some Python."""
        if source is not None:
            code = f"open('starter/Selection.swift', 'w').write({source!r})"
        record = trial.run_trial(self.task / "task.json", CONFIG,
                                 [sys.executable, "-c", code or ""],
                                 self.scratch / "runs", trial_id="t1")
        (self.bin / "calls").write_text("")
        return record

    def evaluate(self):
        folder = evaluate.evaluate(self.task / "task.json", self.home)
        self.assertEqual(list(self.temp.iterdir()), [], "checkout left behind")
        self.assertEqual(len(self.calls("simctl create")), len(self.calls("simctl delete")))
        return folder, json.loads((folder / "evaluation.json").read_text())

    def assertOutcome(self, outcome, reason=""):
        folder, evaluation = self.evaluate()
        verdict = evaluation["verdict"]
        self.assertEqual(verdict["outcome"], outcome, verdict)
        self.assertIn(reason, " ".join(verdict["reasons"]))
        return folder, evaluation

    def assertRefused(self, reason):
        """Nothing was built and nothing was recorded."""
        with self.assertRaisesRegex(grade.Unusable, reason):
            evaluate.evaluate(self.task / "task.json", self.home)
        self.assertEqual(self.calls("build-for-testing"), [])
        self.assertEqual(self.calls("simctl create"), [])
        self.assertEqual(list(self.home.glob("evaluation-*")), [])

    def set_trial(self, **fields):
        path = self.home / "trial.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))


class Outcomes(EvaluateCase):
    def test_fixed_candidate_passes(self):
        record = self.run_trial(REFERENCE + "// mine\n")
        folder, evaluation = self.assertOutcome("passed")
        self.assertEqual(evaluation["trialId"], "t1")
        self.assertEqual(evaluation["candidateDigest"], record["candidateDigest"])
        run = json.loads((folder / "candidate/run.json").read_text())
        self.assertEqual(run["environment"], record["environment"])
        self.assertEqual(run["environmentId"], CONFIG["environmentId"])
        self.assertEqual((run["status"], run["exitCode"]), ("tests-finished", 0))

    def test_untouched_starter_fails(self):
        self.run_trial()
        self.assertEqual((self.home / "candidate.patch").read_bytes(), b"")
        self.assertOutcome("test-failure", "SelectionTests/testReorder failed")

    def test_candidate_that_does_not_build(self):
        self.run_trial("// BUILD-ERROR\n")
        folder, _ = self.assertOutcome("build-failure")
        self.assertFalse((folder / "candidate/results.json").exists())

    def test_candidate_that_hangs(self):
        for name, constant in (("HANG-BUILD", "BUILD_SECONDS"), ("HANG-TEST", "TEST_SECONDS")):
            with self.subTest(name):
                shutil.rmtree(self.home, ignore_errors=True)
                self.run_trial(f"// {name}\n")
                with mock.patch.object(evaluate, constant, 3):
                    self.assertOutcome("timeout")

    def test_missing_report_is_not_a_result(self):
        self.run_trial("// NO-REPORT\n")
        self.assertOutcome("invalid", "results.json is missing")

    def test_reference_that_fails_excludes_the_trial(self):
        self.run_trial(REFERENCE)
        self.set_mode("tests-fail")
        self.assertOutcome("infrastructure-failure")

    def test_simulator_that_does_not_start_excludes_the_trial(self):
        self.run_trial(REFERENCE)
        for mode in ("no-simulator", "no-boot"):
            with self.subTest(mode):
                self.set_mode(mode)
                (self.bin / "calls").write_text("")
                with mock.patch.object(sys, "stderr"):
                    folder = evaluate.evaluate(self.task / "task.json", self.home)
                verdict = json.loads((folder / "evaluation.json").read_text())["verdict"]
                self.assertEqual(verdict["outcome"], "infrastructure-failure", verdict)
                self.assertEqual(self.calls("test-without-building"), [])


class Checkout(EvaluateCase):
    def test_each_run_gets_a_new_simulator_and_the_reference_goes_first(self):
        self.run_trial("// BUILD-ERROR\n")
        self.evaluate()
        builds = self.calls("build-for-testing")
        self.assertIn("id=SIMULATOR-1 ", builds[0])
        self.assertIn("id=SIMULATOR-2 ", builds[1])
        self.assertEqual(len(self.calls("test-without-building")), 1)
        self.assertIn("id=SIMULATOR-1 ", self.calls("test-without-building")[0])
        for call in self.calls("simctl create"):
            self.assertIn("iPhone-17", call)
            self.assertTrue(call.endswith("iOS-26-2"), call)

    def test_checkout_holds_only_the_candidate_and_the_tests(self):
        self.run_trial("// mine\n")
        seen = []

        def build(command, seconds, log, cwd=None):
            if "build-for-testing" in command:
                seen.append({p.relative_to(cwd).as_posix(): p.read_text()
                             for p in cwd.rglob("*") if p.is_file()})
                return 65
            return 0
        with mock.patch.object(evaluate, "run", build):
            evaluate.evaluate(self.task / "task.json", self.home)
        _, candidate = seen
        package = candidate.pop("Package.swift")
        self.assertIn('platforms: [.iOS("17.0")]', package)
        self.assertEqual(candidate, {
            "Sources/Calibration/Selection.swift": "// mine\n",
            "Tests/CalibrationTests/SelectionTests.swift":
                (self.task / "grader/SelectionTests.swift").read_text()})

    def test_build_tools_get_no_other_environment_variables(self):
        seen = self.scratch / "env"
        with mock.patch.dict(os.environ, SYNTHETIC_TOKEN="placeholder"):
            evaluate.run([sys.executable, "-c", "import os; print(sorted(os.environ))"], 30, seen)
        self.assertIn("PATH", seen.read_text())
        self.assertNotIn("SYNTHETIC_TOKEN", seen.read_text())

    def test_tool_that_runs_out_of_time_takes_its_children_along(self):
        beat = self.scratch / "beat"
        child = ("import pathlib, time\nwhile True:\n"
                 f"    pathlib.Path({str(beat)!r}).write_text(str(time.time()))\n"
                 "    time.sleep(0.05)")
        parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
        code = evaluate.run([sys.executable, "-c", parent], 2, self.scratch / "log")
        self.assertIsNone(code)
        time.sleep(0.3)
        last = beat.read_text()
        time.sleep(0.5)
        self.assertEqual(beat.read_text(), last, "the child is still running")

    def test_simulator_that_may_be_left_behind_is_reported(self):
        for code, warned in ((None, True), (1, True), (0, False)):
            with self.subTest(code), mock.patch.object(evaluate, "run", return_value=code), \
                    contextlib.redirect_stderr(io.StringIO()) as errors:
                evaluate.delete_simulator("SIMULATOR-1", self.scratch)
                self.assertEqual("could not delete simulator SIMULATOR-1" in errors.getvalue(),
                                 warned)

    def test_evaluating_again_keeps_the_first_record(self):
        self.run_trial(REFERENCE)
        first, _ = self.evaluate()
        self.set_mode("tests-fail")
        second, _ = self.evaluate()
        self.assertEqual([first.name, second.name], ["evaluation-1", "evaluation-2"])
        verdict = json.loads((first / "evaluation.json").read_text())["verdict"]
        self.assertEqual(verdict["outcome"], "passed")

    def test_digests_are_of_the_files_that_were_tested(self):
        """The task's files can change during the builds, which take many minutes."""
        self.run_trial(REFERENCE)
        folders = {"graderDigest": self.task / "grader", "referenceDigest": self.task / "reference"}
        before = {name: validate.starter_digest(folder) for name, folder in folders.items()}
        record_run, tested = evaluate.record_run, []

        def edit_then_run(folder, manifest, sources, tests, *rest):
            for path in (*folders["graderDigest"].iterdir(), *folders["referenceDigest"].iterdir()):
                path.write_text(path.read_text() + "// edited during the evaluation\n")
            tested.append((sources, tests))
            record_run(folder, manifest, sources, tests, *rest)
        with mock.patch.object(evaluate, "record_run", edit_then_run):
            _, evaluation = self.evaluate()
        self.assertEqual({name: evaluation[name] for name in folders}, before)
        for name, folder in folders.items():
            self.assertNotEqual(validate.starter_digest(folder), before[name])
        for files in (tested[0][0], *(tests for _, tests in tested)):
            self.assertNotIn(b"edited during", b"".join(files.values()))

    def test_verdict_uses_the_manifest_the_evaluation_started_with(self):
        """Candidate code runs before the verdict, so task.json is not read again."""
        path = self.task / "task.json"
        original = path.read_text()
        manifest = json.loads(original)
        edits = {
            "requiredTests": {**manifest, "requiredTests": manifest["requiredTests"][:1]},
            "simulatorRuntime": {**manifest, "simulatorRuntime": "18.0"},
            "minimumSDK": {**manifest, "minimumSDK": "27.0"},
            "revision": {**manifest, "revision": 2}}
        texts = {**{name: json.dumps(edit) for name, edit in edits.items()},
                 "malformed": "{", "deleted": None}
        record_run = evaluate.record_run
        for source, outcome in ((REFERENCE, "passed"), (None, "test-failure")):
            for name, text in texts.items():
                with self.subTest(name, outcome=outcome):
                    path.write_text(original)
                    shutil.rmtree(self.home, ignore_errors=True)
                    self.run_trial(source)

                    def run_then_edit(*args):
                        record_run(*args)
                        path.unlink(missing_ok=True) if text is None else path.write_text(text)
                    with mock.patch.object(evaluate, "record_run", run_then_edit):
                        _, evaluation = self.assertOutcome(outcome)
                    verdict = evaluation["verdict"]
                    self.assertEqual(verdict["taskRevision"], manifest["revision"])
                    self.assertEqual(set(verdict["tests"]), set(manifest["requiredTests"]))

    def test_module_comes_from_the_tests(self):
        tests = self.task / "grader/SelectionTests.swift"
        for text, usable in (("@testable import One\n", True), ("import XCTest\n", False),
                             ("@testable import One\n@testable import Two\n", False)):
            with self.subTest(text):
                files = {tests.name: text.encode()}
                if usable:
                    self.assertEqual(evaluate.module_name(files), "One")
                else:
                    with self.assertRaisesRegex(grade.Unusable, "one module"):
                        evaluate.module_name(files)


class Refusals(EvaluateCase):
    def test_trial_that_was_not_collected(self):
        self.run_trial(code="open('starter/Extra.swift', 'w').write('// extra')")
        self.assertRefused("'failed'")

    def test_trial_of_another_task(self):
        self.run_trial(REFERENCE)
        good = json.loads((self.home / "trial.json").read_text())
        for field, value in {"schemaVersion": 4, "taskId": "other", "taskRevision": 2,
                             "starterDigest": "sha256:" + "0" * 64,
                             "environmentId": " "}.items():
            with self.subTest(field):
                self.set_trial(**{**good, field: value})
                self.assertRefused(field)

    def test_collected_trial_that_contradicts_itself(self):
        self.run_trial(REFERENCE)
        path = self.home / "trial.json"
        good = json.loads(path.read_text())
        for version in (2, 3):
            record = {**good, "schemaVersion": version}
            if version == 2:
                del record["agentLaunched"]
            for field, values in {"taskRevision": (True, 1.0, "1", None),
                                  "stopReason": ("wall-limit", None),
                                  "violations": (["x"], None, False),
                                  "candidateDigest": (None, 1)}.items():
                for value in values:
                    with self.subTest(version=version, field=field, value=value):
                        path.write_text(json.dumps({**record, field: value}))
                        self.assertRefused(field)
                with self.subTest(version=version, missing=field):
                    path.write_text(json.dumps({k: v for k, v in record.items() if k != field}))
                    self.assertRefused(field)

    def test_older_record_versions(self):
        self.run_trial(REFERENCE)
        path = self.home / "trial.json"
        record = json.loads(path.read_text())
        del record["agentLaunched"]
        path.write_text(json.dumps({**record, "schemaVersion": 2}))
        self.assertOutcome("passed")
        shutil.rmtree(self.home / "evaluation-1")
        (self.bin / "calls").write_text("")
        self.set_trial(status="invalid", stopReason="infrastructure-error")
        self.assertRefused("'invalid'")
        del record["environment"]
        path.write_text(json.dumps({**record, "schemaVersion": 1}))
        self.assertRefused("schemaVersion 1 .* Run the trial again")

    def test_version_3_needs_its_launch_marker(self):
        self.run_trial(REFERENCE)
        path = self.home / "trial.json"
        record = json.loads(path.read_text())
        del record["agentLaunched"]
        path.write_text(json.dumps(record))
        self.assertRefused("agentLaunched")

    def test_collected_without_a_launch(self):
        self.run_trial(REFERENCE)
        for value in (False, None, 1, "true"):
            with self.subTest(value):
                self.set_trial(agentLaunched=value)
                self.assertRefused("agentLaunched")

    def test_missing_or_malformed_trial(self):
        self.run_trial(REFERENCE)
        for text in ("[]", "{", None):
            with self.subTest(text):
                path = self.home / "trial.json"
                path.unlink() if text is None else path.write_text(text)
                self.assertRefused("trial.json")

    def test_patch_that_is_missing_or_linked(self):
        self.run_trial(REFERENCE)
        patch = self.home / "candidate.patch"
        moved = patch.rename(self.scratch / "moved")
        self.assertRefused("candidate.patch")
        patch.symlink_to(moved)
        self.assertRefused("candidate.patch")

    def test_patch_that_does_not_match_the_trial(self):
        self.run_trial(REFERENCE)
        patch = self.home / "candidate.patch"
        good = patch.read_bytes()
        new = ("diff --git a/{0} b/{0}\nnew file mode {1}\n--- /dev/null\n+++ b/{0}\n"
               "@@ -0,0 +1 @@\n+// extra\n")
        for name, data, reason in (
                ("altered", good.replace(b"+", b"+ ").replace(b"+ ++", b"+++"), "does not"),
                ("emptied", b"", "candidateDigest"),
                ("garbage", b"not a patch\n", "does not apply"),
                ("extra file", good + new.format("Extra.swift", "100644").encode(),
                 "adds or removes files: Extra.swift"),
                ("link", good + new.format("Link.swift", "120000").encode(), "Link.swift"),
                ("outside", new.format("../Escape.swift", "100644").encode(), "does not apply")):
            with self.subTest(name):
                patch.write_bytes(data)
                self.assertRefused(reason)
        self.assertEqual(list(self.scratch.rglob("Escape.swift")), [])

    def test_patch_that_deletes_an_editable_file(self):
        """The runner never collects this, so a matching digest must not make it acceptable."""
        self.run_trial(REFERENCE)
        starter = (self.task / "starter/Selection.swift").read_text().splitlines(keepends=True)
        (self.home / "candidate.patch").write_text(
            "diff --git a/Selection.swift b/Selection.swift\ndeleted file mode 100644\n"
            "--- a/Selection.swift\n+++ /dev/null\n"
            f"@@ -1,{len(starter)} +0,0 @@\n" + "".join("-" + line for line in starter))
        self.set_trial(candidateDigest=validate.digest({}))
        self.assertRefused("adds or removes files: Selection.swift")

    def test_patch_that_changes_a_file_outside_editable(self):
        starter = {"Fixed.swift": b"old\n", "Open.swift": b"old\n"}
        patch = b"--- a/Fixed.swift\n+++ b/Fixed.swift\n@@ -1 +1 @@\n-old\n+new\n"
        with self.assertRaisesRegex(grade.Unusable, "outside editable: Fixed.swift"):
            evaluate.apply_patch(starter, patch, ["Open.swift"], None)

    def test_different_toolchain_from_the_trial(self):
        self.run_trial(REFERENCE)
        self.set_mode("other-sdk")
        self.assertRefused("sdkVersion")

    def test_missing_runtime(self):
        self.run_trial(REFERENCE)
        self.set_mode("no-runtime")
        self.assertRefused("26.2 is not installed")


class Command(EvaluateCase):
    def command(self):
        return [sys.executable, "-c",
                "import platform, sys; platform.machine = lambda: 'arm64'\n"
                f"sys.path.insert(0, {str(ROOT / 'grader')!r})\n"
                "import evaluate; sys.exit(evaluate.main())",
                str(self.task / "task.json"), str(self.home)]

    def test_exit_codes(self):
        for source, mode, code in ((REFERENCE, "", 0), ("// BUILD-ERROR\n", "", 1),
                                   (REFERENCE, "tests-fail", 3), (REFERENCE, "other-sdk", 2)):
            with self.subTest(code):
                shutil.rmtree(self.home, ignore_errors=True)
                self.set_mode("")
                self.run_trial(source)
                self.set_mode(mode)
                done = subprocess.run(self.command(), capture_output=True, text=True)
                self.assertEqual(done.returncode, code, done.stderr)
                if code != 2:
                    json.loads(done.stdout)

    def test_stopping_cleans_up_without_a_verdict(self):
        self.run_trial("// HANG-TEST\n")
        for number in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(number):
                (self.bin / "calls").write_text("")
                process = subprocess.Popen(
                    self.command(), env={**os.environ, "TMPDIR": str(self.temp)},
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                deadline = time.monotonic() + 30
                while len(self.calls("test-without-building")) < 2:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                process.send_signal(number)
                _, errors = process.communicate(timeout=30)
                self.assertEqual(process.returncode, 3, errors)
                self.assertEqual(len(self.calls("simctl delete")), 2)
                self.assertEqual(list(self.temp.iterdir()), [])
                self.assertEqual(list(self.home.glob("evaluation-*/evaluation.json")), [])


if __name__ == "__main__":
    unittest.main()
