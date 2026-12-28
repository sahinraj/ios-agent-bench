# Pilot scoring

`score.py` combines a run plan with the records of its trials into one JSON report. It never
runs candidate code. It needs Python 3.9 or newer and no packages, and it runs on Linux and macOS.

```sh
python3 scorer/score.py plan.json runs > report.json
python3 -m unittest discover -s tests/scorer
```

`runs` is the directory [the runner](../runner/README.md) writes to, after
[the evaluator](../grader/README.md) has added its results. Several directories can be given.
The exit code is 0 for a complete report, 3 for an incomplete one, and 2 if the plan or a
directory is unusable, in which case there is no report.

The records must come from a machine the candidate could not write to. The scorer checks that they
agree with each other. It cannot tell whether someone forged them.

## The run plan

Write the plan before the first trial and do not change it afterward. Trials that started before
`createdAt` are refused. The scorer trusts that time, so commit the plan somewhere dated.

```json
{
  "schemaVersion": 1,
  "id": "example-pilot",
  "createdAt": "2027-01-05T09:00:00+00:00",
  "runnerDigest": "sha256:...",
  "agent": {
    "agentBuild": "fake-agent-1", "model": "none", "reasoning": null,
    "allowedTools": ["edit"], "environmentId": "local-offline"
  },
  "conditions": {
    "baseline": {"skillDigest": null},
    "intervention": {"skillDigest": "sha256:..."}
  },
  "tasks": [{
    "id": "list-identity", "revision": 1,
    "starterDigest": "sha256:...", "graderDigest": "sha256:...", "referenceDigest": "sha256:...",
    "limits": {"wallSeconds": 900, "tokens": 30000}
  }],
  "trials": [
    {"id": "li-base-1", "taskId": "list-identity", "condition": "baseline",
     "retryIds": ["li-base-1-retry"]},
    {"id": "li-skill-1", "taskId": "list-identity", "condition": "intervention", "retryIds": []}
  ],
  "schedule": {"seed": 7, "order": ["li-skill-1", "li-base-1"]}
}
```

- `agent` applies to both conditions, so they can differ only in their skill. Its fields, and
  `skillDigest`, are those of the runner's `--config` file.
- `starterDigest` and `limits` come from the task's `task.json`. For the other two, run
  `python3 schema/validate.py --digest` on the task's `grader` and `reference` directories.
- `runnerDigest` is `sha256:` followed by the SHA-256 of `runner/trial.py`.
- Give the runner each planned ID with `--trial-id`.
- `retryIds` reserves IDs for retries. Unused ones are not missing.
- `schedule` holds the seed that randomized the order of conditions, and the resulting order of
  every planned trial. Both are in the report and in `planDigest`. The scorer does not redo the
  randomization or check that the trials ran in that order.

`planDigest` identifies the plan by its content. Listing the same tasks, trials or fields in another
order leaves it unchanged, but changing the seed or `schedule.order` changes it.

To check a new plan, score an empty directory. Exit code 3 means that the plan is usable
and every trial is still missing.

## How an attempt counts

Each entry in `trials` counts once, whatever its number of evaluations or retries.

| Result | From | `outcome` |
|---|---|---|
| `passed` | the grader | `passed` |
| `failed` | the grader | `test-failure`, `build-failure`, `timeout` |
| `failed` | the runner | `agent-timeout`, `token-limit`, `agent-error`, `background-process`, `policy-violation` |
| `excluded` | the grader | `infrastructure-failure` |
| `excluded` | the runner, if the agent never launched | `infrastructure-error` |
| `unresolved` | either | `null` |

`timeout` is the candidate's build or tests running out of time. `agent-timeout` is the agent itself.

The runner's `infrastructure-error` is an exclusion only if `trial.json` says `agentLaunched` is
`false`. Otherwise it stays unresolved, because an agent that had started could have caused the
error. Version 2 records do not have that field, so theirs always stay unresolved. Every other
result counts the same in versions 2 and 3.

A retry appears under its planned attempt, in `retries`. It never changes the attempt's result or
the counts, even if the attempt was excluded. Problems with a retry go in `retryIssues`, which
does not affect the score.

## What makes a report incomplete

Any entry in `issues` sets `status` to `incomplete`, and every score and overall difference is
`null`. Counts and results stay visible. The codes are:

- `missing-record`: a trial has no record or no finished evaluation, a number is missing from its
  evaluations, or its last evaluation was interrupted.
- `invalid-evidence`: a record cannot be read, is malformed or contradicts itself, or the grader
  said `invalid`.
- `mismatch`: a record differs from the plan or from the trial it belongs to, an evaluation started
  before its trial, or one task's trials ran in different environments.
- `conflicting-evaluations`: evaluations of one trial have different outcomes.
- `duplicate-trial`: two folders claim one ID, by name or in their records. A retry whose
  records name the planned attempt is one case.
- `unplanned-trial`: a folder is not in the plan.
- `cancelled`: someone stopped the attempt. That is not an infrastructure failure.
- `unconfirmed-exclusion`: the runner recorded an infrastructure error, and nothing shows that it
  came before the agent launched.

An evaluation folder without `evaluation.json` was interrupted. Evaluate the trial again to resolve
it. The interrupted one stays in the report's history.

`complete` means that the evidence is all there. It does not mean that the pilot is large enough or
approved for publication.

## Scores

- A task's `rate` is its passes divided by its eligible attempts, which are `passed` and `failed`.
  It is `null` with no eligible attempts, or while an attempt is unresolved.
- A condition's `score` is the average of its task rates, each with the same weight. One task at 1/1
  and another at 0/3 give 0.5. `tasksWithoutRate` lists the tasks left out.
- `comparison.difference` averages intervention minus baseline over the tasks that have both rates.
  `missingPairs` lists the others. It can differ from subtracting the two scores,
  which may cover different tasks.
- The `sensitivity` figures count exclusions as failures. They can cover tasks that the main
  figures leave out.

Rates are computed exactly and rounded to six decimal places.

An unknown cost is `null`, and one unknown cost makes the condition's `total` `null`. `known` adds up
the rest. Currencies are never combined. Retries are not in these totals, but show their own cost.

The report leaves out raw traces, patches, violation text and the grader's reasons, which can hold
local paths or names the candidate chose. It repeats the plan's IDs and `agent` settings, so keep
private details out of those.
