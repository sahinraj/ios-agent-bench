"""Offline tests for the trial runner. The agent is always tests/runner/fake_agent.py."""
import hashlib
import json
import os
import pathlib
import platform
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
RUNNER = HERE.parents[1] / "runner" / "trial.py"
sys.path[:0] = [str(RUNNER.parent), str(HERE.parents[1] / "grader")]
import evaluate  # noqa: E402
import trial  # noqa: E402
import validate  # noqa: E402  (trial adds schema/ to the path)

COUNTER = "struct Counter {\n    func next(_ value: Int) -> Int { value - 1 }\n}\n"
LABEL = "let label = \"Count\"\n"
TOOLS = {
    "xcodebuild -version": "Xcode 26.6\nBuild version 17F113\n",
    "xcrun --sdk iphonesimulator --show-sdk-version": "26.5\n",
    "xcrun swift --version": "Apple Swift version 6.3.3 (swiftlang-6.3.3)\nTarget: arm64\n",
}


def runtime(version, build, system="iOS", available=True):
    return {"identifier": f"com.apple.CoreSimulator.SimRuntime.{system}-"
            + version.replace(".", "-"),
            "version": version, "buildversion": build, "isAvailable": available}


def listing_digest(files):
    lines = "".join(f"{hashlib.sha256(files[n].encode()).hexdigest()}  {n}\n" for n in sorted(files))
    return "sha256:" + hashlib.sha256(lines.encode()).hexdigest()


def alive(pid):
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                           capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


class TrialCase(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = pathlib.Path(scratch.name).resolve()
        self.temp = self.scratch / "temp"
        self.temp.mkdir()
        patcher = mock.patch.object(tempfile, "tempdir", str(self.temp))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.out = self.scratch / "runs"
        self.note = self.scratch / "note"
        self.task = self.scratch / "counter"
        for name, text in {
            "PROMPT.md": "Make next(_:) count up.\n",
            "starter/Sources/Counter.swift": COUNTER,
            "starter/Sources/Label.swift": LABEL,
            "grader/CounterTests.swift":
                "final class CounterTests: XCTestCase { func testNext() {} }\n",
            "reference/Counter.swift": "// PRIVATE-REFERENCE\n",
        }.items():
            path = self.task / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.manifest = {
            "schemaVersion": 1, "id": "counter", "revision": 4, "title": "Count up",
            "platform": "iOS", "minimumOS": "17.0", "minimumSDK": "26.0",
            "simulatorRuntime": "26.2",
            "difficulty": {"level": "easy", "rationale": "One wrong operator."},
            "prompt": "PROMPT.md", "starter": "starter",
            "starterDigest": listing_digest(
                {"Sources/Counter.swift": COUNTER, "Sources/Label.swift": LABEL}),
            "editable": ["Sources/Counter.swift"], "dependencies": [], "fixtureSeed": 0,
            "limits": {"wallSeconds": 60, "tokens": 5000},
            "grader": "grader", "reference": "reference",
            "requiredTests": ["CounterTests/testNext"], "license": "MIT",
            "provenance": {"origin": "Synthetic.", "exposure": "public"},
        }
        self.tools = dict(TOOLS)
        self.broken_tool = None
        self.runtimes = [runtime("26.5", "23F77"), runtime("26.2", "23C54")]
        self.bin = self.scratch / "bin"
        self.bin.mkdir()
        path = mock.patch.dict(os.environ, PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}")
        path.start()
        self.addCleanup(path.stop)
        self.config = json.loads((HERE / "config.json").read_text())

    def command(self, *args):
        return [sys.executable, str(HERE / "fake_agent.py"), *map(str, args)]

    def prepare(self):
        """Write the manifest, and Xcode's command line tools as scripts with fixed answers."""
        path = self.task / "task.json"
        path.write_text(json.dumps(self.manifest))
        listing = json.dumps({"runtimes": self.runtimes})
        answers = {**self.tools, "xcrun simctl list runtimes -j": listing}
        for name in ("xcodebuild", "xcrun"):
            script = self.bin / name
            script.write_text(
                f"#!{sys.executable}\nimport sys\n"
                f"answer = {answers!r}.get(' '.join([{name!r}, *sys.argv[1:]]))\n"
                "sys.exit('unexpected command') if answer is None else print(answer, end='')\n"
                f"sys.exit({int(name == self.broken_tool)})\n")
            script.chmod(0o755)
        return path

    def run_agent(self, *args, trial_id="t1", **options):
        record = trial.run_trial(self.prepare(), self.config, self.command(*args),
                                 self.out, trial_id=trial_id, **options)
        saved = json.loads((self.out / trial_id / "trial.json").read_text())
        self.assertEqual(saved, record)
        self.assertEqual(list(self.temp.iterdir()), [], "workspace left behind")
        return record

    def assertEnded(self, record, status, stop_reason):
        self.assertEqual((record["status"], record["stopReason"]), (status, stop_reason), record)

    def events(self, trial_id="t1"):
        lines = (self.out / trial_id / "events.jsonl").read_text().splitlines()
        return [json.loads(line) for line in lines]

    def assertAgentGone(self):
        for pid in self.note.read_text().split():
            deadline = time.monotonic() + 2
            while alive(pid) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(alive(pid), f"process {pid} is still running")

    def assertNotLaunched(self, detail):
        record = self.run_agent("look", self.note)
        self.assertEnded(record, "invalid", "infrastructure-error")
        self.assertFalse(self.note.exists(), "the agent ran")
        self.assertIsNone(record["elapsedSeconds"])
        self.assertIsNone(record["candidateDigest"])
        self.assertIs(record["agentLaunched"], False)
        self.assertIn(detail, json.dumps(self.events()))
        return record


class Export(TrialCase):
    def test_agent_sees_only_the_prompt_and_starter(self):
        with mock.patch.dict(os.environ, {"SYNTHETIC_TOKEN": "placeholder",
                                          "SSH_AUTH_SOCK": "/nowhere"}):
            self.assertEnded(self.run_agent("look", self.note), "collected", "completed")
        seen = json.loads(self.note.read_text())
        self.assertEqual(seen["files"], [
            "PROMPT.md", "starter/Sources/Counter.swift", "starter/Sources/Label.swift"])
        self.assertNotIn("SYNTHETIC_TOKEN", seen["env"])
        self.assertNotIn("SSH_AUTH_SOCK", seen["env"])
        self.assertNotEqual(seen["env"]["HOME"], os.environ.get("HOME"))
        self.assertNotIn(str(self.task), json.dumps(seen["env"]))

    def assertRefused(self, detail):
        with self.assertRaisesRegex(trial.InputError, detail):
            self.run_agent("look", self.note)
        self.assertFalse(self.note.exists(), "the agent ran")
        self.assertFalse(self.out.exists(), "a trial was created")

    def test_manifest_must_pass_the_validator(self):
        self.manifest["prompt"] = "task.json"
        self.assertRefused("prompt: overlaps the manifest")
        self.manifest["prompt"] = "grader/CounterTests.swift"
        self.assertRefused("prompt: overlaps grader")
        self.manifest["prompt"] = "../outside.md"
        self.assertRefused("prompt: .* must match")
        self.manifest["prompt"] = "ABSENT.md"
        self.assertRefused("prompt: .* does not exist")
        del self.manifest["prompt"]
        self.assertRefused("prompt: is required")

    def test_starter_must_match_its_digest(self):
        (self.task / "starter/Sources/Label.swift").unlink()
        self.assertRefused("starterDigest")

    def test_starter_changed_after_validation(self):
        original = validate.inspect

        def change_afterward(path):
            result = original(path)
            (self.task / "starter/Sources/Label.swift").write_text("changed")
            return result

        with mock.patch.object(validate, "inspect", change_afterward):
            self.assertNotLaunched("starter")

    def test_prompt_changed_after_validation(self):
        original, prompt = validate.inspect, self.task / "PROMPT.md"

        def grow():
            prompt.write_bytes(b"x" * (validate.MAX_FILE_BYTES + 1))

        def link():
            prompt.unlink()
            prompt.symlink_to("grader/CounterTests.swift")

        for index, (change, detail) in enumerate((
                (grow, "is larger than"), (link, "symlink"),
                (lambda: prompt.chmod(0o755), "is executable"), (prompt.unlink, "does not exist"))):
            def change_afterward(path):
                result = original(path)
                change()
                return result

            with self.subTest(detail), mock.patch.object(validate, "inspect", change_afterward):
                self.out = self.scratch / f"runs{index}"
                self.assertNotLaunched(detail)
            prompt.unlink(missing_ok=True)
            prompt.write_text("Make next(_:) count up.\n")

    def test_oversized_task_files_are_refused_before_a_trial_exists(self):
        (self.task / "PROMPT.md").write_bytes(b"x" * (validate.MAX_FILE_BYTES + 1))
        self.assertRefused("prompt: .* is larger than")

    def test_agent_that_cannot_start(self):
        record = trial.run_trial(self.prepare(), self.config,
                                 [str(self.scratch / "absent")], self.out, trial_id="t1")
        self.assertEnded(record, "invalid", "infrastructure-error")
        self.assertEqual(list(self.temp.iterdir()), [])


class Environment(TrialCase):
    def test_toolchain_is_recorded(self):
        self.assertEqual(self.run_agent("idle")["environment"], {
            "xcodeBuild": "17F113", "sdkVersion": "26.5", "runtimeVersion": "26.2",
            "runtimeBuild": "23C54", "swiftVersion": "6.3.3",
            "architecture": platform.machine()})

    def test_sdk_older_than_the_task_needs(self):
        self.tools["xcrun --sdk iphonesimulator --show-sdk-version"] = "26.9\n"
        self.manifest["minimumSDK"] = "26.10"
        self.assertEqual(self.assertNotLaunched("minimumSDK")["environment"]["sdkVersion"], "26.9")

    def test_oldest_and_newer_supported_sdk(self):
        for index, version in enumerate(("26.0", "26.0.1", "26.10", "27.0")):
            with self.subTest(version):
                self.tools["xcrun --sdk iphonesimulator --show-sdk-version"] = version
                record = self.run_agent("idle", trial_id=f"t{index}")
                self.assertEnded(record, "collected", "completed")

    def test_missing_runtime(self):
        for index, other in enumerate((
            runtime("26.5", "23F77"), runtime("26.20", "23Z1"), runtime("25.2", "22C1"),
            runtime("26.2", "23C54", available=False), runtime("26.2", "23K1", system="tvOS"),
        )):
            with self.subTest(other):
                self.runtimes = [other]
                self.out = self.scratch / f"runs{index}"
                environment = self.assertNotLaunched("simulatorRuntime")["environment"]
                self.assertIsNone(environment["runtimeVersion"])
                self.assertIsNone(environment["runtimeBuild"])

    def test_newest_patch_release_of_the_runtime(self):
        self.runtimes += [runtime("26.2.10", "23C99"), runtime("26.2.9", "23C80")]
        environment = self.run_agent("idle")["environment"]
        self.assertEqual((environment["runtimeVersion"], environment["runtimeBuild"]),
                         ("26.2.10", "23C99"))

    def test_unreadable_toolchain(self):
        for index, (command, answer) in enumerate((
            ("xcodebuild -version", "xcode-select: error"),
            ("xcodebuild -version", None),
            ("xcrun --sdk iphonesimulator --show-sdk-version", ""),
            ("xcrun swift --version", "unknown"),
            ("runtimes", [{"version": "26.2"}]),
            ("runtimes", "none"),
        )):
            with self.subTest(command=command, answer=answer):
                self.tools, self.runtimes = dict(TOOLS), [runtime("26.2", "23C54")]
                if command == "runtimes":
                    self.runtimes = answer
                elif answer is None:
                    del self.tools[command]
                else:
                    self.tools[command] = answer
                self.out = self.scratch / f"runs{index}"
                self.assertIsNone(self.assertNotLaunched("toolchain")["environment"])

    def test_tool_that_answers_but_fails(self):
        self.broken_tool = "xcodebuild"
        self.assertIsNone(self.assertNotLaunched("toolchain")["environment"])


class LaunchEvidence(TrialCase):
    """agentLaunched must be right on every path, because elapsedSeconds and tokens are not proof."""

    def test_agent_that_ran(self):
        for index, (agent, status) in enumerate((("fix", "collected"), ("crash", "failed"))):
            with self.subTest(agent):
                record = self.run_agent(agent, trial_id=f"t{index}")
                self.assertEqual((record["status"], record["agentLaunched"]), (status, True))

    def test_command_the_system_refuses_to_start(self):
        plain = self.scratch / "not-executable"
        plain.write_text("")
        for index, command in enumerate((str(self.scratch / "absent"), str(plain), "nul\0byte")):
            with self.subTest(command):
                record = trial.run_trial(self.prepare(), self.config, [command], self.out,
                                         trial_id=f"t{index}")
                self.assertEnded(record, "invalid", "infrastructure-error")
                self.assertIs(record["agentLaunched"], False)

    def test_no_workspace(self):
        with mock.patch.object(tempfile, "mkdtemp", side_effect=OSError("disk full")):
            record = self.run_agent("look", self.note)
        self.assertEnded(record, "invalid", "infrastructure-error")
        self.assertIs(record["agentLaunched"], False)

    def test_runner_failure_while_the_agent_runs(self):
        def fail(process, *_):
            process.wait()
            raise OSError("lost the agent")

        with mock.patch.object(trial, "drive", fail):
            record = self.run_agent("look", self.note)
        self.assertTrue(self.note.exists(), "the agent did not run")
        self.assertEnded(record, "invalid", "infrastructure-error")
        self.assertIsNone(record["elapsedSeconds"])
        self.assertIsNone(record["tokens"])
        self.assertIs(record["agentLaunched"], True)

    def test_runner_failure_after_the_agent_stopped(self):
        with mock.patch.object(trial, "make_patch", side_effect=OSError("disk full")):
            record = self.run_agent("fix")
        self.assertEnded(record, "invalid", "infrastructure-error")
        self.assertIs(record["agentLaunched"], True)

    def test_start_with_an_unclear_result(self):
        error = subprocess.SubprocessError("unreadable report from the child")
        real = subprocess.Popen

        def unclear(command, *args, **options):
            if command == self.command("idle"):
                raise error
            return real(command, *args, **options)

        with mock.patch.object(subprocess, "Popen", unclear):
            record = self.run_agent("idle")
        self.assertEnded(record, "invalid", "infrastructure-error")
        self.assertIsNone(record["agentLaunched"])

    def test_cancelled_before_the_start(self):
        record = self.run_agent("look", self.note, stop=[signal.SIGINT])
        self.assertFalse(self.note.exists(), "the agent ran")
        self.assertEnded(record, "invalid", "cancelled")
        self.assertIs(record["agentLaunched"], False)


class Limits(TrialCase):
    def allow_short_deadline(self):
        rule = validate.SCHEMA["properties"]["limits"]["properties"]["wallSeconds"]
        patcher = mock.patch.dict(rule, minimum=1)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.manifest["limits"]["wallSeconds"] = 1

    def test_deadline_stops_the_agent_and_its_children(self):
        self.allow_short_deadline()
        started = time.monotonic()
        record = self.run_agent("hang", self.note)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEnded(record, "failed", "wall-limit")
        self.assertGreaterEqual(record["elapsedSeconds"], 1)
        self.assertAgentGone()
        self.assertIn("value + 1", (self.out / "t1/candidate.patch").read_text())

    def test_deadline_holds_while_output_floods(self):
        self.allow_short_deadline()
        self.assertEnded(self.run_agent("flood"), "failed", "wall-limit")

    def test_token_limit_stops_the_agent(self):
        started = time.monotonic()
        record = self.run_agent("spend", 4999, 5000)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEnded(record, "failed", "token-limit")
        self.assertEqual(record["tokens"], 5000)

    def test_overrun_reported_on_the_way_out(self):
        for text in ('usage: {"tokens": 5001}\n', 'usage: {"tokens": 5001}'):
            with self.subTest(text):
                record = self.run_agent("say", text, trial_id=f"t{len(text)}")
                self.assertEnded(record, "failed", "token-limit")

    def test_impossible_limits_are_refused_before_a_trial_exists(self):
        for name in ("wallSeconds", "tokens"):
            for value in (0, -1, True, 1.5, None):
                limits = {"wallSeconds": 60, "tokens": 5000, name: value}
                with self.subTest(limits), self.assertRaises(trial.InputError):
                    self.manifest["limits"] = limits
                    self.run_agent("idle")
        self.assertFalse(self.out.exists())


class Usage(TrialCase):
    def test_unknown_usage_is_null(self):
        record = self.run_agent("idle")
        self.assertEnded(record, "collected", "completed")
        self.assertIsNone(record["tokens"])
        self.assertIsNone(record["cost"])

    def test_latest_report_wins(self):
        record = self.run_agent("fix")
        self.assertEqual(record["tokens"], 1200)
        self.assertEqual(record["cost"], {"amount": "0.0125", "currency": "USD"})

    def test_cost_survives_a_report_without_one(self):
        code = "report(1, cost={'amount': '0.05', 'currency': 'USD'}); report(2)"
        record = self.run_agent("python", code)
        self.assertEnded(record, "collected", "completed")
        self.assertEqual(record["cost"], {"amount": "0.05", "currency": "USD"})

    def test_cost_can_become_known_later(self):
        code = "report(1, cost=None); report(2, cost={'amount': '0.05', 'currency': 'USD'})"
        record = self.run_agent("python", code)
        self.assertEnded(record, "collected", "completed")
        self.assertEqual(record["cost"], {"amount": "0.05", "currency": "USD"})

    def test_unusable_reports_fail_the_trial(self):
        cost = 'usage: {"tokens": 1, "cost": {"amount": %s, "currency": %s}}\n'
        for index, text in enumerate((
            "usage: soon\n", "usage: []\n", 'usage: {"tokens": -1}\n',
            'usage: {"tokens": true}\n', 'usage: {"tokens": 1.5}\n',
            'usage: {"tokens": 9}\nusage: {"tokens": 8}\n',
            cost % ("0.5", '"USD"'), cost % ('"-1"', '"USD"'), cost % ('"1"', '"usd"'),
            cost % ('"2"', '"USD"') + cost % ('"1"', '"USD"'),
            cost % ('"1"', '"USD"') + cost % ('"1"', '"EUR"'),
            cost % ('"1"', '"USD"') + 'usage: {"tokens": 2, "cost": null}\n',
            "usage: " + "[" * 100000 + "\n",
        )):
            with self.subTest(text[:80]):
                record = self.run_agent("say", text, trial_id=f"t{index}")
                self.assertEnded(record, "failed", "agent-error")

    def test_long_ordinary_line_is_ignored(self):
        code = "print('x' * 300000); report(7)"
        record = self.run_agent("python", code)
        self.assertEnded(record, "collected", "completed")
        self.assertEqual(record["tokens"], 7)


class Edits(TrialCase):
    def test_allowed_edit_becomes_a_patch_that_applies(self):
        record = self.run_agent("fix")
        self.assertEnded(record, "collected", "completed")
        self.assertEqual(record["violations"], [])
        fixed = COUNTER.replace("- 1", "+ 1")
        self.assertEqual(record["candidateDigest"], listing_digest(
            {"Sources/Counter.swift": fixed, "Sources/Label.swift": LABEL}))
        subprocess.run(["git", "apply", "--whitespace=nowarn", str(self.out / "t1/candidate.patch")],
                       cwd=self.task / "starter", check=True)
        self.assertEqual((self.task / "starter/Sources/Counter.swift").read_text(), fixed)

    def test_awkward_content_survives_the_patch(self):
        for index, content in enumerate((b"no newline at end", b"a\r\nb\r\n", b"\xff\x00\x01", b"")):
            with self.subTest(content):
                self.run_agent("python", f"SOURCE.write_bytes({content!r})", trial_id=f"t{index}")
                source = self.task / "starter/Sources/Counter.swift"
                source.write_text(COUNTER)
                subprocess.run(["git", "apply", "--whitespace=nowarn", str(self.out / f"t{index}/candidate.patch")],
                               cwd=self.task / "starter", check=True)
                self.assertEqual(source.read_bytes(), content)
                source.write_text(COUNTER)

    def test_patch_ignores_a_repository_around_the_workspace(self):
        for command in (["init", "-q"], ["config", "core.autocrlf", "true"],
                        ["config", "core.abbrev", "16"]):
            subprocess.run(["git", "-C", str(self.scratch), *command], check=True)
        for index, (before, after) in enumerate((
                (b"a\nb\n", b"a\nc\n"), (b"a\r\nb\r\n", b"a\r\nc\r\n"))):
            with self.subTest(before):
                diff = self.scratch / f"diff{index}"
                trial.write_tree(diff, {"a/File.swift": before, "b/File.swift": after})
                patch = trial.make_patch(diff)
                self.assertRegex(patch, rb"(?m)^index [0-9a-f]{7}\.\.[0-9a-f]{7} ")
                digest = validate.starter_digest(diff / "b")
                self.assertEqual(
                    evaluate.apply_patch({"File.swift": before}, patch, ["File.swift"], digest),
                    {"File.swift": after})

    def test_no_edit(self):
        record = self.run_agent("idle")
        self.assertEnded(record, "collected", "completed")
        self.assertEqual(record["candidateDigest"], self.manifest["starterDigest"])
        self.assertEqual((self.out / "t1/candidate.patch").read_bytes(), b"")

    def test_forbidden_edits(self):
        cases = {
            "pathlib.Path('starter/Sources/Label.swift').write_text('x')": "Label.swift",
            "pathlib.Path('starter/Sources/Label.swift').unlink()": "Label.swift",
            "pathlib.Path('starter/Sources/Extra.swift').write_text('')": "Extra.swift",
            "pathlib.Path('starter/.hidden').write_text('')": ".hidden",
            "pathlib.Path('Package.swift').write_text('')": "Package.swift",
            "pathlib.Path('PROMPT.md').write_text('')": "PROMPT.md",
            "SOURCE.unlink()": "Counter.swift",
            "SOURCE.unlink(); SOURCE.symlink_to('Label.swift')": "Counter.swift",
            "SOURCE.unlink(); SOURCE.mkdir()": "Counter.swift",
            "SOURCE.unlink(); os.mkfifo(SOURCE)": "Counter.swift",
            "SOURCE.chmod(0o755)": "Counter.swift",
            "SOURCE.write_bytes(b'x' * (1 << 20) + b'x')": "Counter.swift",
            "os.rename('starter', 'moved'); os.symlink('moved', 'starter')": "starter",
            "w = os.getcwd(); os.rename(w, w + '2'); os.symlink(w + '2', w)": ".",
        }
        for index, (code, name) in enumerate(cases.items()):
            with self.subTest(code):
                record = self.run_agent("python", "fix()\n" + code, trial_id=f"t{index}")
                self.assertEnded(record, "failed", "completed")
                self.assertTrue(any(name in v for v in record["violations"]), record)

    def test_patch_holds_only_allowed_edits(self):
        self.run_agent("python", "fix(); pathlib.Path('starter/Extra.swift').write_text('x')")
        patch = (self.out / "t1/candidate.patch").read_text()
        self.assertIn("Counter.swift", patch)
        self.assertNotIn("Extra.swift", patch)

    def test_many_forbidden_files_stay_bounded(self):
        code = "[pathlib.Path(f'junk{n}').write_text('') for n in range(500)]"
        record = self.run_agent("python", code)
        self.assertEnded(record, "failed", "completed")
        self.assertLessEqual(len(record["violations"]), trial.MAX_VIOLATIONS)

    @unittest.skipIf(os.geteuid() == 0, "root ignores file permissions")
    def test_unreadable_directory(self):
        code = "os.mkdir('locked'); pathlib.Path('locked/a').write_text(''); os.chmod('locked', 0)"
        record = self.run_agent("python", code)
        self.assertEnded(record, "failed", "completed")
        self.assertTrue(any("locked" in v for v in record["violations"]), record)


class Lifecycle(TrialCase):
    def test_failed_agent(self):
        record = self.run_agent("crash")
        self.assertEnded(record, "failed", "agent-error")
        self.assertIn("value + 1", (self.out / "t1/candidate.patch").read_text())

    def test_child_left_running_is_stopped(self):
        started = time.monotonic()
        self.assertEnded(self.run_agent("leave-child", self.note), "collected", "completed")
        self.assertLess(time.monotonic() - started, 5)
        self.assertAgentGone()

    def test_child_that_leaves_the_process_group_fails_the_trial(self):
        self.addCleanup(lambda: os.kill(int(self.note.read_text().split()[1]), signal.SIGKILL))
        self.assertEnded(self.run_agent("escape", self.note), "failed", "background-process")

    def test_unfinished_line_from_an_escaped_process(self):
        """Output that is still open can end mid-report, which is not the agent's error."""
        for index, (text, reason, tokens) in enumerate((
                ('usage: {"tokens": 12', "background-process", None),
                ('usage: {"tokens": 12}', "background-process", 12),
                ('usage: {"tokens": 5001}', "token-limit", 5001),
                ('usage: soon\nusage: {"tokens": 12', "agent-error", None))):
            with self.subTest(text):
                note = self.scratch / f"note{index}"
                self.addCleanup(
                    lambda note=note: os.kill(int(note.read_text().split()[1]), signal.SIGKILL))
                code = (f"spawn({str(note)!r}, start_new_session=True); "
                        f"sys.stdout.write({text!r})")
                record = self.run_agent("python", code, trial_id=f"t{index}")
                self.assertEnded(record, "failed", reason)
                self.assertEqual(record["tokens"], tokens)

    def test_unfinished_report_at_the_end_of_output(self):
        self.assertEnded(self.run_agent("say", 'usage: {"tokens": 12'), "failed", "agent-error")

    def test_used_trial_id_is_refused(self):
        self.run_agent("fix")
        before = {p.name: p.read_bytes() for p in (self.out / "t1").iterdir()}
        with self.assertRaises(trial.InputError):
            self.run_agent("look", self.note)
        self.assertFalse(self.note.exists(), "the agent ran again")
        self.assertEqual(before, {p.name: p.read_bytes() for p in (self.out / "t1").iterdir()})

    def test_unsafe_trial_id_is_refused(self):
        for value in ("../t1", "", ".", "a/b", "a\n"):
            with self.subTest(value), self.assertRaises(trial.InputError):
                self.run_agent("idle", trial_id=value)

    def test_configuration_must_be_complete(self):
        for change in ({"model": ""}, {"model": None}, {"condition": "other"}, {"extra": 1},
                       {"allowedTools": "edit"}, {"skillDigest": "latest"}):
            with self.subTest(change), self.assertRaises(trial.InputError):
                trial.run_trial(self.prepare(), {**self.config, **change},
                                self.command("idle"), self.out)
        del self.config["model"]
        with self.assertRaises(trial.InputError):
            self.run_agent("idle")
        self.assertFalse(self.out.exists())

    def test_runner_failure_after_the_agent_is_infrastructure(self):
        with mock.patch.object(trial, "make_patch", side_effect=OSError("disk full")):
            self.assertEnded(self.run_agent("fix"), "invalid", "infrastructure-error")

    def test_no_room_for_a_workspace_still_leaves_a_record(self):
        with mock.patch.object(tempfile, "mkdtemp", side_effect=OSError("disk full")):
            self.assertEnded(self.run_agent("fix"), "invalid", "infrastructure-error")

    def test_record_contents(self):
        record = self.run_agent("fix")
        self.assertEqual(set(record), {
            "schemaVersion", "trialId", "startedAt", "taskId", "taskRevision", "starterDigest",
            "condition", "agentBuild", "model", "reasoning", "skillDigest", "allowedTools",
            "environmentId", "environment", "system", "runnerDigest", "limits", "agentLaunched",
            "elapsedSeconds", "tokens", "cost", "candidateDigest", "violations", "stopReason", "status"})
        self.assertEqual(record["schemaVersion"], 3)
        self.assertEqual((record["taskId"], record["taskRevision"]), ("counter", 4))
        self.assertEqual(record["limits"], {"wallSeconds": 60, "tokens": 5000})
        self.assertNotIn(str(self.scratch), json.dumps(record))

    def test_start_is_logged_before_the_agent_runs(self):
        log = self.out / "t1/events.jsonl"
        code = f"pathlib.Path({str(self.note)!r}).write_text(pathlib.Path({str(log)!r}).read_text())"
        self.run_agent("python", code)
        self.assertEqual(json.loads(self.note.read_text().splitlines()[0])["event"], "started")
        self.assertEqual(self.events()[-1]["event"], "finished")


class CommandLine(TrialCase):
    def start(self, *agent):
        return subprocess.Popen(
            [sys.executable, str(RUNNER), str(self.prepare()),
             "--config", str(HERE / "config.json"), "--out", str(self.out),
             "--trial-id", "t1", "--", *self.command(*agent)],
            env={**os.environ, "TMPDIR": str(self.temp)},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def finish(self, process):
        output = process.communicate(timeout=10)
        self.assertEqual(list(self.temp.iterdir()), [], "workspace left behind")
        return process.returncode, output

    def test_exit_status(self):
        for agent, expected in ((("fix",), 0), (("crash",), 1)):
            with self.subTest(agent):
                self.out = self.scratch / agent[0]
                code, output = self.finish(self.start(*agent))
                self.assertEqual(code, expected, output)
        self.runtimes = []
        self.out = self.scratch / "invalid"
        self.assertEqual(self.finish(self.start("fix"))[0], 3)

    def test_bad_manifest_names_the_problem(self):
        del self.manifest["limits"]
        code, (_, error) = self.finish(self.start("fix"))
        self.assertEqual(code, 2)
        self.assertIn("limits", error)
        self.assertNotIn("Traceback", error)

    def test_interruption_cleans_up_and_leaves_a_record(self):
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(number.name):
                self.out = self.scratch / number.name
                self.note = self.scratch / f"note-{number.name}"
                process = self.start("hang", self.note)
                deadline = time.monotonic() + 10
                while not (self.note.exists() and self.note.read_text()):
                    self.assertLess(time.monotonic(), deadline, "the agent did not start")
                    time.sleep(0.02)
                process.send_signal(number)
                process.send_signal(number)
                code, output = self.finish(process)
                self.assertEqual(code, 3, output)
                self.assertAgentGone()
                record = json.loads((self.out / "t1/trial.json").read_text())
                self.assertEnded(record, "invalid", "cancelled")
                self.assertIs(record["agentLaunched"], True)
                self.assertEqual(self.events()[-1]["event"], "finished")


if __name__ == "__main__":
    unittest.main()
