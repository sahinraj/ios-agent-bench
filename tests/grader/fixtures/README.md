# Grader fixtures

Each directory is one synthetic run of `list-identity`, which requires iOS 26.2.

| Directory | `runtimeVersion` in `run.json` | `osVersion` in `results.json` | Tests |
|---|---|---|---|
| `reference` | 26.2 | 26.2 | pass |
| `starter` | 26.2 | 26.2 | fail |
| `wrong-simulator` | 26.5 | 26.5 | pass |
| `contradictory-simulator` | 26.5 | 26.2 | pass |
| `version-1` | none, because it is an old record | 26.2 | pass |

Grade a pair from the repository root:

```sh
f=tests/grader/fixtures
python3 grader/grade.py tasks/list-identity/task.json $f/CANDIDATE $f/CONTROL
```

| Candidate | Control | Outcome | Why |
|---|---|---|---|
| `reference` | `reference` | `passed` | The right simulator, and every test passes |
| `starter` | `reference` | `test-failure` | The candidate's tests fail |
| `wrong-simulator` | `wrong-simulator` | `infrastructure-failure` | Everything agrees on a simulator the task does not accept |
| `contradictory-simulator` | `wrong-simulator` | `invalid` | Xcode's report disagrees with `run.json` |
| `version-1` | `reference` | `invalid` | The old record has no environment evidence |

The candidates in the third and fourth rows differ only in the `osVersion` of their report.
