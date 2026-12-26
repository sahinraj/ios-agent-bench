"""Run scripts/land against a stand-in `gh` that records every call and touches nothing."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

LAND = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "land"
HEAD, BASE = "a" * 40, "b" * 40
FAKE_GH = """#!{python}
import json, os, pathlib, sys
root = pathlib.Path(os.environ["FAKE_GH"])
state = json.loads((root / "state.json").read_text())
path, extra = sys.argv[2], sys.argv[3:]
with open(root / "calls", "a") as calls:
    calls.write(json.dumps([path, extra]) + "\\n")
if path == "user":
    reply = {{"login": "sahinraj"}}
elif path.endswith("/merge"):
    reply = state["merge"]
elif "/statuses/" in path:
    reply = None if state["reset"] is None and "state=pending" in extra else {{}}
elif "/compare/" in path:
    reply = {{"status": "ahead"}}
elif "/runs?" in path:
    reply = {{"workflow_runs": [{{"id": 1, "head_repository": {{"id": 7}}, "conclusion": "success",
             "html_url": "run", "jobs_url": "https://api.github.com/jobs"}}]}}
elif path == "jobs":
    reply = {{"jobs": [{{"name": n, "conclusion": "success"}}
                     for n in ("Repository hygiene", "iOS calibration")]}}
else:
    reply = state["pulls"].pop(0) if len(state["pulls"]) > 1 else state["pulls"][0]
    (root / "state.json").write_text(json.dumps(state))
if reply is None:
    sys.exit("HTTP 405")
print(json.dumps(reply))
"""


def pull(**changes):
    return {"state": "open", "draft": False, "html_url": "pr",
            "head": {"sha": HEAD, "repo": {"id": 7}},
            "base": {"sha": BASE, "ref": "main"}, **changes}


class LandTests(unittest.TestCase):
    def land(self, *flags, base=BASE, pulls=None, merge=None, reset=True):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            (root / "gh").write_text(FAKE_GH.format(python=sys.executable))
            (root / "gh").chmod(0o755)
            (root / "calls").touch()
            (root / "state.json").write_text(json.dumps(
                {"pulls": pulls or [pull()], "merge": merge, "reset": reset}))
            environment = {**os.environ, "FAKE_GH": folder,
                           "PATH": folder + os.pathsep + os.environ["PATH"]}
            result = subprocess.run([sys.executable, str(LAND), "5", HEAD, base, *flags],
                                    env=environment, capture_output=True, text=True)
            calls = [json.loads(line) for line in (root / "calls").read_text().splitlines()]
        states = [value for path, extra in calls if "/statuses/" in path
                  for value in extra if value.startswith("state=")]
        return result, calls, states

    def test_lands_a_validated_pull_request(self):
        result, calls, states = self.land("--land", merge={"merged": True, "sha": "c" * 40})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(states, ["state=success"])
        self.assertIn(f"sha={HEAD}", calls[-1][1])

    def test_without_land_nothing_is_written(self):
        result, calls, _ = self.land()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(all(not extra for _, extra in calls))

    def test_malformed_base_stops_before_any_request(self):
        for base in ("main", BASE[:7], BASE + "\n", BASE.upper()):
            with self.subTest(base=base):
                result, calls, _ = self.land("--land", base=base)
                self.assertIn("full commit SHA", result.stderr)
                self.assertEqual(calls, [])

    def test_pull_request_changed_during_checks_is_not_validated(self):
        changes = {"closed": {"state": "closed"}, "draft": {"draft": True},
                   "retargeted": {"base": {"sha": BASE, "ref": "other"}},
                   "new head": {"head": {"sha": "d" * 40, "repo": {"id": 7}}},
                   "new base": {"base": {"sha": "d" * 40, "ref": "main"}}}
        for name, change in changes.items():
            with self.subTest(name):
                result, _, states = self.land("--land", pulls=[pull(), pull(**change)],
                                              merge={"merged": True, "sha": "c" * 40})
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(states, [])

    def test_failed_merge_withdraws_validation(self):
        for name, merge in {"refused": None, "not merged": {"merged": False}}.items():
            with self.subTest(name):
                result, _, states = self.land("--land", merge=merge)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(states, ["state=success", "state=pending"])

    def test_failed_withdrawal_is_reported(self):
        result, _, _ = self.land("--land", merge=None, reset=None)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("still says success", result.stderr)


if __name__ == "__main__":
    unittest.main()
