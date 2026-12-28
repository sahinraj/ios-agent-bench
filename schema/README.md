# Task manifest, version 1

Every task directory holds one `task.json`. The runner and the grader both read it.
Validate it offline with Python 3.9 or newer and no packages:

```sh
python3 schema/validate.py tasks/list-identity/task.json
python3 -m unittest discover -s tests/schema
```

[The calibration manifest](../tasks/list-identity/task.json) passes.
[The rejected example](../tests/schema/fixtures/rejected/task.json) exports its grader as
the starter, allows zero tokens and names no tests. The command exits 0 when every
manifest passes. Otherwise it exits 1 and prints one `field: reason` line per problem.

## What the candidate sees

Only `prompt` and the files under `starter` may be exported. The manifest itself,
`grader` and `reference` stay with the evaluator, and validation fails if either exported
path overlaps them. `editable` paths are relative to `starter`. Every other path is
relative to the task directory.

## Rules beyond the schema

[task.schema.json](task.schema.json) defines fields, types and limits. The validator also checks that:

- No path in the manifest is absolute, hidden, passes through a symlink or uses dot segments.
- The task directory is not a symlink, and the path given for it goes through no symlink inside
  this repository, even one before a `..`. Links at or above the repository are allowed, because
  `/tmp` and `/var` are links on a Mac. Folders outside this repository are not checked.
- Task files are regular, not executable and at most 1 MiB each. No two names inside
  the starter, grader or reference differ only by case.
- `id` matches the task directory, and no two manifests in one run share an `id`.
  Naming the same file twice is allowed.
- `minimumOS` is not newer than `minimumSDK` or `simulatorRuntime`. Those two are not compared,
  because a newer SDK can build for an older runtime. The evaluator must check the installed
  SDK and runtime against the manifest, since this validator never looks at them.
- Each `editable` file exists in the starter.
- Each required test is declared inside its named suite in the grader's Swift source.
  This is a text check. Nested block comments, raw strings and functions nested inside
  methods can fool it. It does not prove that the test ran.

Version 1 accepts only iOS tasks with public exposure, the MIT license and no
dependencies. A change to any of these needs a new `schemaVersion` or a schema review.

## Starter digest

Write one line per starter file, sorted by path: the file's SHA-256 in hex, two spaces
and the path relative to `starter`. The digest is the SHA-256 of that listing.
Print it with:

```sh
python3 schema/validate.py --digest tasks/list-identity/starter
```

Changing the prompt, starter, grader, reference or environment needs a new `revision`.
The digest covers only the starter, so review the other changes by hand.
