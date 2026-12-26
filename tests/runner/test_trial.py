"""Offline tests for the trial runner. The agent is always tests/runner/fake_agent.py."""
import hashlib
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
RUNNER = HERE.parents[1] / "runner" / "trial.py"
sys.path.insert(0, str(RUNNER.parent))
import trial  # noqa: E402

COUNTER = "struct Counter {\n    func next(_ value: Int) -> Int { value - 1 }\n}\n"
LABEL = "let label = \"Count\"\n"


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
            "grader/CounterTests.swift": "// PRIVATE-GRADER\n",
            "reference/Counter.swift": "// PRIVATE-REFERENCE\n",
        }.items():
            path = self.task / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.manifest = {
            "schemaVersion": 1, "id": "counter", "revision": 4, "prompt": "PROMPT.md",
            "starter": "starter", "editable": ["Sources/Counter.swift"],
            "starterDigest": listing_digest(
                {"Sources/Counter.swift": COUNTER, "Sources/Label.swift": LABEL}),
            "limits": {"wallSeconds": 20, "tokens": 5000},
            "grader": "grader", "reference": "reference",
        }
        self.config = json.loads((HERE / "config.json").read_text())

    def command(self, *args):
        return [sys.executable, str(HERE / "fake_agent.py"), *map(str, args)]

    def run_agent(self, *args, trial_id="t1", **options):
        record = trial.run_trial(self.task, self.manifest, self.config, self.command(*args),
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

    def assertNotLaunched(self, detail):
        record = self.run_agent("look", self.note)
        self.assertEnded(record, "invalid", "infrastructure-error")
        self.assertFalse(self.note.exists(), "the agent ran")
        self.assertIsNone(record["elapsedSeconds"])
        self.assertIsNone(record["candidateDigest"])
        self.assertIn(detail, json.dumps(self.events()))

    def test_missing_prompt(self):
        (self.task / "PROMPT.md").unlink()
        self.assertNotLaunched("PROMPT.md")

    def test_missing_starter_file(self):
        (self.task / "starter/Sources/Label.swift").unlink()
        self.assertNotLaunched("starterDigest")

    def test_missing_starter_directory(self):
        self.manifest["starter"] = "absent"
        self.assertNotLaunched("absent")

    def test_editable_file_absent_from_starter(self):
        self.manifest["editable"] = ["Sources/Absent.swift"]
        self.assertNotLaunched("Absent.swift")

    def test_link_in_starter(self):
        path = self.task / "starter/Sources/Label.swift"
        path.unlink()
        path.symlink_to(self.task / "grader/CounterTests.swift")
        self.assertNotLaunched("Label.swift")

    def test_linked_prompt(self):
        (self.task / "PROMPT.md").unlink()
        (self.scratch / "outside.md").write_text("outside")
        (self.task / "PROMPT.md").symlink_to(self.scratch / "outside.md")
        self.assertNotLaunched("prompt")

    def test_path_outside_the_task(self):
        (self.scratch / "outside.md").write_text("outside")
        for value in ("../outside.md", str(self.scratch / "outside.md")):
            with self.subTest(value):
                self.manifest["prompt"] = value
                self.out = self.scratch / f"runs{len(value)}"
                self.assertNotLaunched("prompt")

    def test_private_material_blocks_the_export(self):
        self.manifest["prompt"] = "grader/CounterTests.swift"
        self.assertNotLaunched("grader")
        self.manifest.update(prompt="PROMPT.md", reference="starter/Sources")
        self.out = self.scratch / "again"
        self.assertNotLaunched("reference")

    def test_manifest_blocks_the_export(self):
        (self.task / "task.json").write_text(json.dumps(self.manifest))
        self.manifest["prompt"] = "task.json"
        self.assertNotLaunched("task.json")

    def test_agent_that_cannot_start(self):
        record = trial.run_trial(self.task, self.manifest, self.config,
                                 [str(self.scratch / "absent")], self.out, trial_id="t1")
        self.assertEnded(record, "invalid", "infrastructure-error")
        self.assertEqual(list(self.temp.iterdir()), [])


class Limits(TrialCase):
    def test_deadline_stops_the_agent_and_its_children(self):
        self.manifest["limits"]["wallSeconds"] = 1
        started = time.monotonic()
        record = self.run_agent("hang", self.note)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEnded(record, "failed", "wall-limit")
        self.assertGreaterEqual(record["elapsedSeconds"], 1)
        self.assertAgentGone()
        self.assertIn("value + 1", (self.out / "t1/candidate.patch").read_text())

    def test_deadline_holds_while_output_floods(self):
        self.manifest["limits"]["wallSeconds"] = 1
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
                limits = {"wallSeconds": 20, "tokens": 5000, name: value}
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
                trial.run_trial(self.task, self.manifest, {**self.config, **change},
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
            "environmentId", "system", "runnerDigest", "limits", "elapsedSeconds", "tokens",
            "cost", "candidateDigest", "violations", "stopReason", "status"})
        self.assertEqual(record["schemaVersion"], 1)
        self.assertEqual((record["taskId"], record["taskRevision"]), ("counter", 4))
        self.assertEqual(record["limits"], {"wallSeconds": 20, "tokens": 5000})
        self.assertNotIn(str(self.scratch), json.dumps(record))

    def test_start_is_logged_before_the_agent_runs(self):
        log = self.out / "t1/events.jsonl"
        code = f"pathlib.Path({str(self.note)!r}).write_text(pathlib.Path({str(log)!r}).read_text())"
        self.run_agent("python", code)
        self.assertEqual(json.loads(self.note.read_text().splitlines()[0])["event"], "started")
        self.assertEqual(self.events()[-1]["event"], "finished")


class CommandLine(TrialCase):
    def start(self, *agent):
        (self.task / "task.json").write_text(json.dumps(self.manifest))
        return subprocess.Popen(
            [sys.executable, str(RUNNER), str(self.task / "task.json"),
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
        self.manifest["starter"] = "absent"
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
                self.assertEqual(self.events()[-1]["event"], "finished")


if __name__ == "__main__":
    unittest.main()
