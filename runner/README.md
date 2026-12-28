# Offline trial runner, record version 3

Runs one agent attempt at one task and records how it ended. It does not grade and it
makes no network calls. It needs a Mac with Xcode, the simulator runtime the task names, Git
and Python 3.9 or newer. The tests replace Xcode's tools with scripts, so they also run on Linux.

```sh
python3 -m unittest discover -s tests/runner
python3 runner/trial.py tasks/list-identity/task.json \
    --config tests/runner/config.json --out runs \
    -- python3 -c 'open("starter/Selection.swift", "a").write("// edited\n")'
```

`runs/` is ignored by Git. Keep it private.

## Before the agent starts

The task must pass [the manifest validator](../schema/README.md), or no trial is created.
Then the installed simulator SDK must be at least `minimumSDK`, and an available iOS runtime
must have the same major and minor version as `simulatorRuntime`. If not, or if Xcode's tools
cannot be read, the trial ends as `infrastructure-error` without starting the agent.

`environment` holds `xcodeBuild`, `sdkVersion`, `runtimeVersion`, `runtimeBuild`,
`swiftVersion` and `architecture`. It is `null` if the tools could not be read. The two runtime fields are `null` if no installed runtime matches. The runner does not boot a
simulator.

## What the agent gets

It starts in a temporary workspace holding `PROMPT.md` and `starter/`. The copy
must match the starter digest, and the prompt is checked again for links, permissions and size
before it is copied. The grader, reference and `task.json` are never copied.
The agent gets an empty `HOME` and `TMPDIR`, plus `PATH`, `LANG` and `DEVELOPER_DIR` if set.
No other environment variables are passed on. The workspace is deleted afterward.

**This is not a sandbox.** The agent runs as the current user and can read any file that user
can read, including the grader in this checkout. It also has network access. Use the runner
only with agents you trust until it runs inside a disposable machine without the grader.

## Reporting usage

An agent adapter can print cumulative totals to standard output, one per line. Cost is optional:

```text
usage: {"tokens": 1200, "cost": {"amount": "0.0125", "currency": "USD"}}
```

Other output is discarded, including standard error. An agent that never reports has unknown
usage, recorded as `null`, and its token limit cannot be enforced. A malformed or decreasing
report ends the trial as `agent-error`, and so does a `null` cost after a known one. A report
that leaves out the cost keeps the last one.

If an escaped process still holds the output open, a last line with no newline may be half
written. It counts if it is a usable report, and otherwise the trial ends as `background-process`.

## Output

Each trial writes to `<out>/<trial id>/`. A used ID is refused, so a retry needs a new one.

- `events.jsonl` logs each step, starting before the agent launches. It can contain local paths.
  A log with no `finished` event means the runner itself was killed.
- `candidate.patch` holds only allowed edits, with paths relative to the starter.
- `trial.json` is written last, after cleanup.

`status` says what to do with the trial:

| Status | Meaning | `stopReason` |
|---|---|---|
| `collected` | Ready for [evaluation](../grader/README.md). Not a pass. | `completed` |
| `failed` | Counts as a failed attempt | `wall-limit`, `token-limit`, `agent-error`, `background-process`, or `completed` with `violations` |
| `invalid` | Not the agent's result, so excluded | `infrastructure-error`, `cancelled` |

Reaching a limit exactly counts as hitting it. `agent-error` covers a nonzero exit.
Violations are any added, deleted or changed file outside `editable`, and an editable file that
was deleted, made executable, replaced by a link or grown past 1 MiB. At most 50 are listed.
Empty folders are ignored because a patch cannot carry them.

`agentLaunched` says whether the agent's process started. The runner sets it around the launch
itself, so it does not depend on elapsed time or usage, which can both be missing after a launch:

| `agentLaunched` | Meaning |
|---|---|
| `false` | It never started. The runner stopped first, or the system refused to start the command. |
| `true` | It started, even if the runner failed later or the trial was cancelled. |
| `null` | The runner tried to start it and cannot tell what happened. Treat it as unknown. |

It is `true` for every `collected` or `failed` trial. An `infrastructure-error` is confirmed to have
happened before the launch only if this is `false`.

Version 2 added `environment` and version 3 added `agentLaunched`, which every new record has. The
evaluator still accepts a `collected` version 2 record, because its agent must have run. It refuses
version 1, which has no toolchain evidence, so run those trials again.

The remaining fields copy the task revision and the `--config` file, then add the runner digest,
operating system, elapsed seconds and usage. `candidateDigest` uses the manifest's starter
digest format and covers the starter with the allowed edits applied. It is `null` if
the agent never ran, or if the runner failed before computing it.

The command exits 0 for `collected`, 1 for `failed`, 3 for `invalid` and 2 if the request
was unusable and no trial was created.

## Stopping

At a limit, on Ctrl-C, SIGTERM or SIGHUP, and after a normal exit, the runner kills the agent's
whole process group. A process that moved to another group is reported as `background-process`
if it still holds the output pipe, but the runner cannot kill it. One that also closed
the pipe goes unnoticed. A disposable machine is the real fix for both.
