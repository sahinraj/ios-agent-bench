"""Check which labels the script inside labeler.yml picks for a changed path."""
import pathlib
import re
import textwrap
import unittest

WORKFLOW = pathlib.Path(__file__).resolve().parents[2] / ".github/workflows/labeler.yml"


def load_labels_for():
    # The workflow must not check out code, so its script lives in the YAML. Run only this function.
    source = re.search(r"^ +def labels_for\(.*?^ +return found$", WORKFLOW.read_text(),
                       re.MULTILINE | re.DOTALL)
    namespace = {}
    exec(textwrap.dedent(source.group()), namespace)
    return namespace["labels_for"]


class LabelTests(unittest.TestCase):
    def test_each_area_gets_its_label(self):
        labels_for = load_labels_for()
        expected = {
            ".github/workflows/verify.yml": {"ci"},
            ".githooks/pre-push": {"ci"},
            "scripts/land": {"ci"},
            "scripts/calibrate": {"ci"},
            "scripts/hygiene.py": {"ci"},
            "tests/land/test_land.py": {"ci"},
            "tests/labeler/test_labeler.py": {"ci"},
            "schema/validate.py": {"schema"},
            "tests/schema/test_validate.py": {"schema"},
            "grader/grade.py": {"grader"},
            "tests/grader/test_grade.py": {"grader"},
            "runner/trial.py": {"runner"},
            "tests/runner/test_trial.py": {"runner"},
            "scorer/score.py": {"scorer"},
            "tests/scorer/test_score.py": {"scorer"},
            "tasks/list-identity/task.json": {"task"},
            "docs/index.html": {"documentation"},
            "README.md": {"documentation"},
            "LICENSE": set(),
        }
        for path, labels in expected.items():
            with self.subTest(path):
                self.assertEqual(labels_for([path]), labels)
        self.assertEqual(labels_for(["scorer/score.py", "scripts/land"]), {"scorer", "ci"})


if __name__ == "__main__":
    unittest.main()
