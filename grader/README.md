# Result validation

`grade.py` decides what one trial's test results mean. It reads files and never builds or
runs candidate code. `evaluate.py` does the building and testing, then calls it. Both need
Python 3.9 or newer and no packages.

```sh
python3 grader/grade.py TASK_JSON CANDIDATE_RUN CONTROL_RUN
python3 -m unittest discover -s tests/grader
```

It prints a JSON verdict. The exit code is 0 for a pass, 1 for a scored failure, 3 when the
trial has no score, and 2 when the task manifest or command is unusable.

## From a trial to a verdict

On a Mac with the task's simulator runtime, evaluate a trial that [the runner](../runner/README.md)
ended as `collected`:

```sh
python3 grader/evaluate.py tasks/list-identity/task.json runs/TRIAL_ID
```

It applies `candidate.patch` to a new copy of the starter. The result must hold the same
files, differ only in `editable` ones and match the trial's `candidateDigest`. The toolchain
must be the one in `trial.json`. That record must be version 2 or 3 and consistent with
`collected`: it `completed` with no violations. Otherwise it exits 2 without building anything.

The reference is built and tested first, as the control, and then the candidate. Each gets
a new checkout and a new iPhone simulator, and both are deleted afterward. Building, starting the
simulator and testing may take 10 minutes each. The package's module is the one the task's tests
import with `@testable import`.

Everything is recorded in `runs/TRIAL_ID/evaluation-1/`:

- `control/` and `candidate/` hold the evidence described below, plus tool logs, which can
  contain local paths.
- `evaluation.json` is written last. It holds the trial ID, the digests of the candidate, tests
  and reference, and the `verdict`. A folder without it was stopped early and has no result.

Evaluating again adds `evaluation-2` and keeps the first. Report every evaluation, since a
later one does not replace a scored one. The exit codes are the same as for `grade.py`.

**This is not a sandbox.** The candidate's code runs as the current user, with network access. It
could read the reference or change the evidence. Read the patch first, and evaluate only
candidates you trust until this runs on a disposable machine.

## Input

Take the task manifest from a trusted checkout, never from the candidate. It has to pass
[the manifest validator](../schema/README.md) first, so keep it in its task directory.

Each run directory holds what the evaluator recorded for one build:

- `run.json`, for example [the reference fixture](../tests/grader/fixtures/reference/run.json).
  `schemaVersion` is 2. Version 1 records are `invalid` because they have no `environment`.
  `status` is `tests-finished`, `build-failed`, `timed-out` or `infrastructure-error`.
  `exitCode` belongs to the test command and is null unless tests finished.
  `environment` describes the machine and the simulator chosen for the run, even if that
  simulator then failed to start:
  - `xcodeBuild` from `xcodebuild -version`
  - `sdkVersion` from `xcrun --sdk iphonesimulator --show-sdk-version`
  - `runtimeVersion` and `runtimeBuild` from `version` and `buildversion` in `xcrun simctl list -j`
  - `swiftVersion` and `architecture`
- `results.json`, only when tests ran:
  `xcrun xcresulttool get test-results tests --path tests.xcresult > results.json`

The control run is the reference solution, built and tested in the same environment as the
candidate. It shows whether a failure belongs to the candidate or to the machine.

[The fixtures](../tests/grader/fixtures/README.md) show each kind of evidence and its verdict.

## Outcomes

| Outcome | Eligible | When |
|---|---|---|
| `passed` | true | Every required test ran once and passed, with nothing unexpected |
| `test-failure` | true | A required test failed |
| `build-failure` | true | The candidate did not build |
| `timeout` | true | The candidate ran out of time |
| `infrastructure-failure` | false | The control failed too, or the SDK or simulator is wrong for the task |
| `invalid` | null | The evidence is missing, incomplete or contradictory |

The SDK must be at least the task's `minimumSDK`. The simulator must be the task's
`simulatorRuntime`, though its patch release may differ. Xcode's report must name the same
simulator version that `run.json` records, otherwise the evidence is `invalid`. That comes
first: a wrong environment excludes a trial only when neither run's evidence is `invalid`.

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

On a Mac with the simulator runtime the task names, a fake agent's trial goes from the runner to
a verdict. Then the starter, a candidate that does not compile and one that exits early are graded
from real results. With a second iOS runtime installed, it also checks that a trial on the wrong
simulator is excluded. Each run starts a new simulator, so allow about 5 minutes per run on a
hosted Mac:

```sh
python3 tests/grader/calibrate.py
```
