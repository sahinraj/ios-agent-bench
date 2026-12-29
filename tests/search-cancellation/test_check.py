"""Simulator choice in check.py. Run: python3 -m unittest discover -s tests/search-cancellation"""
import contextlib
import io
import json
import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tasks/search-cancellation"))

import check  # noqa: E402


def pick(*runtimes, device="iPhone 17", platform="iOS"):
    """Run pick_simulator for a 26.2 task on a Mac with one device on each runtime."""
    devices = {f"com.apple.CoreSimulator.SimRuntime.{platform}-{runtime}":
               [{"name": device, "udid": runtime}] for runtime in runtimes}
    replies = ["26.2\n", json.dumps({"devices": devices})]
    manifest = {"minimumSDK": "26.2", "simulatorRuntime": "26.2"}
    with mock.patch.object(check, "tool", side_effect=replies), \
            mock.patch.object(check, "MANIFEST", manifest), \
            contextlib.redirect_stdout(io.StringIO()) as output:
        return check.pick_simulator(), output.getvalue()


class PickSimulator(unittest.TestCase):
    def test_exact_runtime(self):
        self.assertEqual(pick("26-2")[0], "26-2")

    def test_patch_release(self):
        chosen, output = pick("26-2-1")
        self.assertEqual(chosen, "26-2-1")
        self.assertIn("iOS 26.2.1,", output)

    def test_newest_patch_release_wins_in_any_order(self):
        for runtimes in (("26-2", "26-2-9", "26-2-10"), ("26-2-10", "26-2-9", "26-2")):
            self.assertEqual(pick("26-5", *runtimes)[0], "26-2-10")

    def test_other_releases_are_rejected(self):
        for runtime in ("26-5", "26-1", "26-20", "27-2", "26-5-2", "18-26-2"):
            with self.subTest(runtime), self.assertRaisesRegex(SystemExit, "iOS 26.2,"):
                pick(runtime)

    def test_other_devices_are_rejected(self):
        for other in ({"device": "iPad Air"}, {"platform": "watchOS"}):
            with self.subTest(other), self.assertRaises(SystemExit):
                pick("26-2", **other)


if __name__ == "__main__":
    unittest.main()
