# Result validation

`grade.py` decides what one trial's test results mean. It reads files and never builds or
runs candidate code. It needs Python 3.9 or newer and no packages.

```sh
python3 grader/grade.py TASK_JSON CANDIDATE_RUN CONTROL_RUN
python3 -m unittest discover -s tests/grader
```

It prints a JSON verdict. The exit code is 0 for a pass, 1 for a scored failure, 3 when the
trial has no score, and 2 when the task manifest or command is unusable.

## Input

The task manifest supplies `id`, `revision` and `requiredTests`. Take it from a trusted
checkout, never from the candidate.

Each run directory holds what the evaluator recorded for one build:

- `run.json`, for example [the reference fixture](../tests/grader/fixtures/reference/run.json).
  `status` is `tests-finished`, `build-failed`, `timed-out` or `infrastructure-error`.
  `exitCode` belongs to the test command and is null unless tests finished.
- `results.json`, only when tests ran:
  `xcrun xcresulttool get test-results tests --path tests.xcresult > results.json`

The control run is the reference solution, built and tested in the same environment as the
candidate. It shows whether a failure belongs to the candidate or to the machine.

## Outcomes

| Outcome | Eligible | When |
|---|---|---|
| `passed` | true | Every required test ran once and passed, with nothing unexpected |
| `test-failure` | true | A required test failed |
| `build-failure` | true | The candidate did not build |
| `timeout` | true | The candidate ran out of time |
| `infrastructure-failure` | false | The control failed too |
| `invalid` | null | The evidence is missing, incomplete or contradictory |

The four scored outcomes need a passing control. `invalid` means someone has to look. It is
not an exclusion, because a candidate can cause a skipped or missing test and must not
improve its score that way. For the same reason, an infrastructure error with a passing
control is `invalid`. A failed attempt counts even if a retry passes.

Verdicts contain test IDs and fixed wording. Failure messages stay out because they can
contain local paths.

## Why xUnit output is not accepted

With Swift 6.4.4 on Linux, `swift test --parallel --xunit-output` reports a skipped test as
passed. It also reports three passes when the candidate calls `exit(0)` before any
assertion, and the command itself exits 0.

## Calibration

On a Mac with Xcode and an iPhone simulator, this grades real results for the reference, the
starter, a candidate that does not compile and one that exits early:

```sh
python3 tests/grader/calibrate.py
```
