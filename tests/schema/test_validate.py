"""Offline contract tests. Run: python3 -m unittest discover -s tests/schema"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
CALIBRATION = ROOT / "tasks/list-identity"
FIXTURES = ROOT / "tests/schema/fixtures"
sys.path.insert(0, str(ROOT / "schema"))

import validate  # noqa: E402


class AcceptedManifests(unittest.TestCase):
    def test_calibration_task(self):
        self.assertEqual(validate.check(CALIBRATION / "task.json"), [])

    def test_independent_sample(self):
        self.assertEqual(validate.check(FIXTURES / "counter-clamp/task.json"), [])


class ManifestCase(unittest.TestCase):
    """Each test breaks one thing in a fresh copy of the valid calibration task."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = pathlib.Path(scratch.name)
        self.task = self.scratch / "list-identity"
        shutil.copytree(CALIBRATION, self.task)
        self.path = self.task / "task.json"
        self.manifest = json.loads(self.path.read_text())
        self.assertEqual(validate.check(self.path), [], "control must start valid")

    def save(self):
        self.path.write_text(json.dumps(self.manifest))

    def assertRejected(self, field, reason):
        errors = validate.check(self.path)
        self.assertTrue(
            any(e.startswith(field + ":") and reason in e for e in errors),
            f"expected {field}: ...{reason}..., got {errors}",
        )

    def reject(self, changed, value, reason, field=None):
        """Set one dotted field and expect an error that names it, or names `field`."""
        field = field or changed
        target = self.manifest
        *parents, leaf = changed.split(".")
        for name in parents:
            target = target[name]
        original = target[leaf]
        target[leaf] = value
        self.save()
        with self.subTest(field=field, value=value):
            self.assertRejected(field, reason)
        target[leaf] = original


class PathRejection(ManifestCase):
    def test_absolute_paths(self):
        for field in ("prompt", "starter", "grader", "reference"):
            self.reject(field, "/etc/hosts", "relative path")
        self.reject("editable", ["/etc/hosts"], "relative path")

    def test_traversal_and_ambiguous_paths(self):
        for value in ("../list-identity/README.md", "starter/../README.md", "./README.md",
                      "starter//README.md", "README.md/", "", ".", "..", "~/README.md",
                      "starter\\README.md", "C:/README.md", "README.md\n", "README.md\0"):
            self.reject("prompt", value, "relative path")

    def test_hidden_paths(self):
        self.reject("prompt", ".git/config", "relative path")

    def test_symlinked_prompt(self):
        prompt = self.task / "README.md"
        prompt.rename(self.scratch / "outside.md")
        prompt.symlink_to(self.scratch / "outside.md")
        self.assertRejected("prompt", "symlink")

    def test_symlinked_parent_directory(self):
        (self.task / "starter").rename(self.scratch / "outside")
        (self.task / "starter").symlink_to(self.scratch / "outside", True)
        self.assertRejected("starter", "symlink")

    def test_symlink_inside_starter(self):
        (self.task / "starter/Extra.swift").symlink_to(self.task / "grader/SelectionTests.swift")
        self.assertRejected("starter", "symlink")

    def test_dangling_symlink_inside_starter(self):
        (self.task / "starter/Extra.swift").symlink_to("missing.swift")
        self.assertRejected("starter", "symlink")

    def test_symlink_inside_grader(self):
        (self.task / "grader/Extra.swift").symlink_to(self.task / "starter/Selection.swift")
        self.assertRejected("grader", "symlink")

    def test_symlinked_manifest_and_task_directory(self):
        real = self.task / "real.json"
        self.path.rename(real)
        self.path.symlink_to(real)
        self.assertRejected("task.json", "symlink")
        self.path.unlink()
        real.rename(self.path)
        self.task.rename(self.scratch / "elsewhere")
        self.task.symlink_to(self.scratch / "elsewhere", True)
        self.assertRejected("task.json", "symlink")

    def test_symlinked_parent_inside_the_repository(self):
        """Links above the repository are fine. On a Mac, /tmp and /var are links."""
        (self.scratch / "repo/real").mkdir(parents=True)
        self.task.rename(self.scratch / "repo/real/list-identity")
        (self.scratch / "repo/tasks").symlink_to("real", True)
        (self.scratch / "link").symlink_to("repo", True)
        for root in ("repo", "link"):
            for start in ("repo", "link"):
                with self.subTest(root=root, start=start), mock.patch.object(
                        validate, "REPOSITORY", self.scratch / root):
                    self.path = self.scratch / start / "tasks/list-identity/task.json"
                    self.assertRejected("task.json", "symlink")
                    self.path = self.scratch / start / "real/list-identity/task.json"
                    self.assertEqual(validate.check(self.path), [])

    def test_parent_steps_that_leave_or_stay_inside_the_repository(self):
        """A relative path to a Mac's temporary folder leaves the repository, then meets /var."""
        (self.scratch / "repo/real").mkdir(parents=True)
        shutil.copytree(self.task, self.scratch / "repo/real/list-identity")
        (self.scratch / "repo/tasks").symlink_to("real", True)
        (self.scratch / "repo/alias").symlink_to("real/list-identity", True)
        (self.scratch / "var").symlink_to(".", True)
        with mock.patch.object(validate, "REPOSITORY", self.scratch / "repo"):
            for path in ("repo/../var/list-identity", "repo/real/../../var/list-identity",
                         "repo/real/../real/list-identity"):
                with self.subTest(path):
                    self.assertEqual(validate.check(self.scratch / path / "task.json"), [])
            for path in ("repo/real/../tasks/list-identity", "repo/../repo/tasks/list-identity",
                         "repo/alias/../list-identity", "repo/tasks/../real/list-identity",
                         "repo/tasks/../../repo/real/list-identity", "var/repo/tasks/list-identity"):
                with self.subTest(path):
                    self.path = self.scratch / path / "task.json"
                    self.assertRejected("task.json", "symlink")

    def test_oversized_files(self):
        for name, field in (("README.md", "prompt"), ("starter/Selection.swift", "starter"),
                            ("grader/SelectionTests.swift", "grader"),
                            ("reference/Selection.swift", "reference")):
            path = self.task / name
            original = path.read_bytes()
            with self.subTest(name):
                path.write_bytes(original.ljust(1 << 20))
                self.assertFalse([e for e in validate.check(self.path) if "larger" in e])
                path.write_bytes(original.ljust((1 << 20) + 1))
                self.assertRejected(field, "is larger than 1048576 bytes")
            path.write_bytes(original)

    def test_executable_prompt_or_manifest(self):
        for name, field in (("README.md", "prompt"), ("task.json", "task.json")):
            (self.task / name).chmod(0o755)
            with self.subTest(name=name):
                self.assertRejected(field, "executable")
            (self.task / name).chmod(0o644)

    def test_missing_or_wrong_kind(self):
        self.reject("prompt", "MISSING.md", "does not exist")
        self.reject("prompt", "starter", "regular file")
        self.reject("starter", "README.md", "directory")


class CandidateSeparation(ManifestCase):
    def test_starter_cannot_contain_or_sit_inside_grading_material(self):
        self.reject("starter", "grader", "overlaps grader")
        self.reject("starter", "reference", "overlaps reference")
        shutil.copytree(self.task / "grader", self.task / "starter/grader")
        self.reject("grader", "starter/grader", "overlaps starter")

    def test_case_only_difference_still_overlaps(self):
        (self.task / "GRADER").mkdir(exist_ok=True)
        self.reject("starter", "GRADER", "overlaps grader")

    def test_prompt_cannot_expose_grading_material(self):
        self.reject("prompt", "grader/SelectionTests.swift", "overlaps grader")
        self.reject("prompt", "reference/Selection.swift", "overlaps reference")
        self.reject("prompt", "task.json", "overlaps the manifest")

    def test_editable_files_must_exist_in_starter(self):
        self.reject("editable", ["Package.swift"], "not in the starter")
        self.reject("editable", ["../grader/SelectionTests.swift"], "relative path")
        self.reject("editable", [], "at least 1")

    def test_duplicate_editable_files(self):
        self.reject("editable", ["Selection.swift", "Selection.swift"], "duplicate")
        self.reject("editable", ["Selection.swift", "selection.swift"], "duplicate")

    def test_starter_names_that_collide_on_a_mac(self):
        (self.task / "starter/selection.swift").write_text("")
        if len(list((self.task / "starter").iterdir())) == 1:
            self.skipTest("this file system ignores case")
        self.assertRejected("starter", "collides")

    def test_hidden_or_executable_starter_files(self):
        extra = self.task / "starter/.DS_Store"
        extra.write_text("")
        self.assertRejected("starter", ".DS_Store")
        extra.unlink()
        (self.task / "starter/Selection.swift").chmod(0o755)
        self.assertRejected("starter", "executable")

    def test_special_file_in_starter(self):
        os.mkfifo(self.task / "starter/pipe")
        self.assertRejected("starter", "regular file")


class StarterDigest(ManifestCase):
    def test_changed_added_and_renamed_files(self):
        source = self.task / "starter/Selection.swift"
        original = source.read_bytes()
        source.write_bytes(original + b"\n")
        self.assertRejected("starterDigest", "does not match")
        source.write_bytes(original)
        self.assertEqual(validate.check(self.path), [])
        (self.task / "starter/Extra.swift").write_text("")
        self.assertRejected("starterDigest", "does not match")
        (self.task / "starter/Extra.swift").unlink()
        source.rename(self.task / "starter/Renamed.swift")
        self.assertRejected("starterDigest", "does not match")

    def test_placeholder_or_missing_digest(self):
        self.reject("starterDigest", "<fill me in>", "must match")
        self.reject("starterDigest", "sha256:" + "0" * 64, "does not match")
        del self.manifest["starterDigest"]
        self.save()
        self.assertRejected("starterDigest", "required")

    def test_digest_is_the_documented_listing(self):
        starter = FIXTURES / "counter-clamp/starter"
        names = ["Sources/Counter/Counter+Label.swift", "Sources/Counter/Counter.swift"]
        listing = "".join(
            f"{hashlib.sha256((starter / n).read_bytes()).hexdigest()}  {n}\n" for n in names)
        expected = "sha256:" + hashlib.sha256(listing.encode()).hexdigest()
        self.assertEqual(validate.starter_digest(starter), expected)


class RequiredTests(ManifestCase):
    def test_missing_ids(self):
        self.reject("requiredTests", [], "at least 1")
        del self.manifest["requiredTests"]
        self.save()
        self.assertRejected("requiredTests", "required")

    def test_duplicate_ids(self):
        ids = self.manifest["requiredTests"]
        self.reject("requiredTests", ids + ids[:1], "duplicate")

    def test_ids_absent_from_the_grader(self):
        ids = self.manifest["requiredTests"]
        self.reject("requiredTests", ids + ["SelectionTests/testInvented"], "not declared")
        self.reject("requiredTests", ["OtherTests/testReorder"], "not declared")
        self.reject("requiredTests", ["SelectionTests/testReord"], "not declared")

    def test_id_named_only_in_a_comment_or_string(self):
        grader = self.task / "grader/SelectionTests.swift"
        grader.write_text(grader.read_text().replace("XCTestCase {", """XCTestCase {
    // func testCommented() {}
    /* func testBlock() {} */
    let text = "func testQuoted() {}"
""", 1))
        for name in ("testCommented", "testBlock", "testQuoted"):
            self.reject("requiredTests", ["SelectionTests/" + name], "not declared")

    def test_id_declared_in_another_suite(self):
        with (self.task / "grader/SelectionTests.swift").open("a") as grader:
            grader.write("final class LaterTests: XCTestCase { func testLater() {} }\n")
        self.reject("requiredTests", ["SelectionTests/testLater"], "not declared")

    def test_malformed_ids(self):
        for value in ("testReorder", "SelectionTests/", "SelectionTests/testReorder()", 7):
            self.reject("requiredTests", [value], "requiredTests")


class Budgets(ManifestCase):
    def test_impossible_limits(self):
        for name in ("wallSeconds", "tokens"):
            for value in (0, -1, 10**12):
                self.reject("limits." + name, value, "must be at")
            for value in (True, "900", 900.5, None):
                self.reject("limits." + name, value, "integer")

    def test_missing_or_unknown_limit(self):
        self.manifest["limits"] = {"wallSeconds": 900, "retries": 2}
        self.save()
        self.assertRejected("limits.tokens", "required")
        self.assertRejected("limits.retries", "unknown")

    def test_non_finite_number(self):
        self.path.write_text(self.path.read_text().replace("900", "Infinity"))
        self.assertRejected("task.json", "Infinity")


class ManifestShape(ManifestCase):
    def test_unknown_version_and_field(self):
        self.reject("schemaVersion", 2, "must be 1")
        self.reject("schemaVersion", True, "must be 1")
        self.manifest["leaderboard"] = True
        self.save()
        self.assertRejected("leaderboard", "unknown")

    def test_every_field_is_required(self):
        for name in list(self.manifest):
            value = self.manifest.pop(name)
            self.save()
            with self.subTest(field=name):
                self.assertRejected(name, "required")
            self.manifest[name] = value

    def test_id_must_match_its_directory(self):
        self.reject("id", "other-task", "directory")

    def test_same_task_id_twice(self):
        copy = self.scratch / "again/list-identity"
        shutil.copytree(self.task, copy)
        errors = validate.check_all([self.path, copy / "task.json"])
        self.assertTrue(any("duplicate task id" in e for e in errors), errors)

    def test_same_manifest_named_twice_is_not_a_duplicate(self):
        relative = os.path.relpath(self.path)
        for paths in ([self.path, self.path], [str(self.path), str(self.path)],
                      [self.path, pathlib.Path(str(self.path))], [self.path, relative]):
            with self.subTest(paths=paths):
                self.assertEqual(validate.check_all(paths), [])

    def test_sdk_or_runtime_below_the_deployment_target(self):
        self.reject("minimumSDK", "16.4", "newer than minimumSDK", field="minimumOS")
        self.reject("simulatorRuntime", "16.4", "newer than simulatorRuntime", field="minimumOS")
        self.manifest.update(minimumSDK="26.0", simulatorRuntime="26.0")
        self.reject("minimumOS", "26.1", "newer than minimumSDK")
        self.reject("minimumOS", "26.1", "newer than simulatorRuntime")
        self.reject("minimumOS", "seventeen", "must match")

    def test_newer_sdk_with_an_older_compatible_runtime(self):
        self.manifest.update(minimumOS="17.0", minimumSDK="26.6", simulatorRuntime="26.2")
        self.save()
        self.assertEqual(validate.check(self.path), [])
        self.manifest.update(simulatorRuntime="17.0")
        self.save()
        self.assertEqual(validate.check(self.path), [])

    def test_versions_compare_as_numbers(self):
        self.manifest.update(minimumOS="26.9", minimumSDK="26.10", simulatorRuntime="26.10")
        self.save()
        self.assertEqual(validate.check(self.path), [])

    def test_dependencies_are_not_supported_yet(self):
        self.reject("dependencies", ["https://example.com/package"], "at most 0")

    def test_repeated_json_key(self):
        text = self.path.read_text()
        self.path.write_text(text.replace("{", '{"revision": 9,', 1))
        self.assertRejected("task.json", "repeated key")

    def test_unreadable_json(self):
        for data in (b"", b"[]", b"null", b"{", b"\xff\xfe", b"[" * 100000):
            self.path.write_bytes(data)
            with self.subTest(data=data[:10]):
                self.assertRejected("task.json", "")

    def test_missing_manifest(self):
        self.path.unlink()
        self.assertRejected("task.json", "does not exist")

    def test_wrong_types_never_crash(self):
        for name in list(self.manifest):
            for value in (None, 7, [], {}, [None], [{}], "x"):
                original = self.manifest[name]
                self.manifest[name] = value
                self.save()
                with self.subTest(field=name, value=value):
                    self.assertIsInstance(validate.check(self.path), list)
                self.manifest[name] = original


class CommandLine(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "schema/validate.py"), *map(str, args)],
                              capture_output=True, text=True)

    def test_accepts_and_rejects(self):
        good = self.run_cli(CALIBRATION / "task.json")
        self.assertEqual((good.returncode, good.stderr), (0, ""))
        self.assertIn("list-identity revision 1", good.stdout)
        bad = self.run_cli(CALIBRATION / "task.json", FIXTURES / "rejected/task.json")
        self.assertEqual(bad.returncode, 1)
        for field in ("starter:", "limits.tokens:", "requiredTests:"):
            self.assertIn(field, bad.stderr)

    def test_prints_a_digest(self):
        result = self.run_cli("--digest", CALIBRATION / "starter")
        self.assertEqual(result.stdout.strip(), validate.starter_digest(CALIBRATION / "starter"))

    def test_no_arguments_is_an_error(self):
        self.assertEqual(self.run_cli().returncode, 2)


if __name__ == "__main__":
    unittest.main()
