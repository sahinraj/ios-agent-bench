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
    workflow = path.split("/workflows/")[1].split("/")[0]
    reply = {{"workflow_runs": [{{"id": 1, "head_repository": {{"id": 7}}, "conclusion": conclusion,
             "html_url": workflow, "jobs_url": "https://api.github.com/jobs/" + workflow}}
             for conclusion in state["runs"][workflow]]}}
elif path.startswith("jobs/"):
    reply = {{"jobs": [{{"name": name, "conclusion": conclusion}}
                     for name, conclusion in state["jobs"][path[len("jobs/"):]].items()]}}
else:
    reply = state["pulls"].pop(0) if len(state["pulls"]) > 1 else state["pulls"][0]
    (root / "state.json").write_text(json.dumps(state))
if reply is None:
    sys.exit("HTTP 405")
print(json.dumps(reply))
"""
RUNS = {"verify.yml": ["success"], "suites.yml": ["success"]}
JOBS = {"verify.yml": {"Repository hygiene": "success", "iOS calibration": "success"},
        "suites.yml": {"All suites": "success"}}


def pull(**changes):
    return {"state": "open", "draft": False, "html_url": "pr",
            "head": {"sha": HEAD, "repo": {"id": 7}},
            "base": {"sha": BASE, "ref": "main"}, **changes}


class LandTests(unittest.TestCase):
    def land(self, *flags, base=BASE, pulls=None, merge=None, reset=True,
             runs=RUNS, jobs=JOBS):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            (root / "gh").write_text(FAKE_GH.format(python=sys.executable))
            (root / "gh").chmod(0o755)
            (root / "calls").touch()
            (root / "state.json").write_text(json.dumps(
                {"pulls": pulls or [pull()], "merge": merge, "reset": reset,
                 "runs": runs, "jobs": jobs}))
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

    def test_missing_or_unsuccessful_check_blocks_landing(self):
        cases = {}
        for workflow, jobs in JOBS.items():
            cases[f"{workflow} never ran"] = {"runs": {**RUNS, workflow: []}}
            for conclusion in ("failure", "cancelled", None):
                cases[f"{workflow} {conclusion}"] = {"runs": {**RUNS, workflow: [conclusion]}}
            for job in jobs:
                others = {name: result for name, result in jobs.items() if name != job}
                cases[f"{job} missing"] = {"jobs": {**JOBS, workflow: others}}
                for conclusion in ("failure", "skipped", None):
                    cases[f"{job} {conclusion}"] = {
                        "jobs": {**JOBS, workflow: {**jobs, job: conclusion}}}
        for name, case in cases.items():
            with self.subTest(name):
                result, _, states = self.land(
                    "--land", merge={"merged": True, "sha": "c" * 40}, **case)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(states, [])

    def test_ruleset_requires_the_same_checks(self):
        ruleset = json.loads((LAND.parents[1] / ".github/rules/main.json").read_text())
        required = next(rule["parameters"]["required_status_checks"] for rule in ruleset["rules"]
                        if rule["type"] == "required_status_checks")
        # 15368 is GitHub Actions, so no other app can report these checks.
        self.assertEqual({check["context"] for check in required
                          if check.get("integration_id") == 15368},
                         {job for jobs in JOBS.values() for job in jobs})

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
