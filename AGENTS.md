# Developer contract

Start from a named issue, fork and use a feature branch. Limit edits to the
assigned paths. Write a failing behavioral test first, then a minimal fix.
Show the failure, green result and unchanged controls in the PR. Use synthetic
examples. Do not modify the grader, CI, hooks, rules or reference solution to
make your change pass. Infrastructure work needs its own issue and owner review.

Run python3 scripts/hygiene.py and scripts/calibrate before requesting review.
Install local hooks after reviewing them with git config --local core.hooksPath .githooks.
Only the maintainer validates and merges. Never use owner credentials in a developer
agent session. Never approve your own patch, post review statuses, publish results,
force-push shared branches or enable auto-merge.
