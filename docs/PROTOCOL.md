# iOS Agent Bench · protocol 0.1 draft

## Question and unit of analysis

Can an agent repair a small iOS project while preserving behavior outside the request?
A trial is one agent, one exact model configuration, one task revision, one condition,
one fresh workspace and one bounded attempt. The primary comparison pairs baseline
and intervention on the same task. A run with a skill changes only the versioned
skill content and records the additional tokens. Public calibration results describe
practice tasks. Reserve claims of generalization for an independently held-out set.

## Milestones and test-driven handoffs

| Phase | Deliverable and owner role | Acceptance evidence |
|---|---|---|
| 0.0 calibration | Maintainer runs list-identity | Starter fails the named assertion. Reference passes on host and simulator. This checks model logic only. |
| 0.1 task contract | Schema developer owns task metadata and validation | Reject malformed budgets, duplicate IDs, traversal, links and forbidden edits. Validate two independent sample manifests. |
| 0.2 trial runner | Runner developer builds workspace export and lifecycle | Export only prompt and starter, record exact versions, capture a patch, stop at budget, clean up on cancellation. No provider needed for fake-agent tests. |
| 0.3 grader | Grader developer builds clean-room execution | Apply only allowed edits in a fresh checkout. Verify tests really ran using structured test results and expected IDs. Classify build failure, behavioral failure, timeout and infrastructure failure separately. |
| 0.4 tasks | One developer per task, separate grader review | Five independently runnable tasks, each with red starter, green reference, two plausible wrong fixes and repeatability evidence. |
| 0.5 comparison | Evaluation developer runs the paired pilot | Predeclare budgets and exclusions. Verify two fake-agent controls, then run the funded pilot. Publish trial counts and failure categories. |
| 1.0 release | Maintainer freezes manifests, runner and report | Ten qualified tasks, independently reproduced pilot, contamination statement, provenance, support policy and signed-off archive. |
| 1.x | Maintainer tracks SDK changes and retires exposed holdouts | New SDK results have distinct environment IDs. Preserve old scores and release correction notes. |

## Task contract

Use stable task IDs and integer task revisions. Require title, platform, difficulty rationale,
prompt, starter digest, editable files, allowed dependency policy, minimum SDK, simulator
runtime, fixture seed, time and token limits, expected test IDs, license and provenance.
Keep grading expectations and reference code in the evaluator workspace. The build
manifest must come from a trusted revision. Include the candidate source as data
in an explicitly scoped checkout and inspect it before compiling.

1. Derive a behavioral test from each requirement. Add a normal control, boundary case,
   adversarially plausible wrong implementation, and regression test for unaffected behavior.
2. Establish the starter builds. Capture a named failed assertion. Syntax errors and missing
   simulator runtimes cannot satisfy the red phase. Freeze the oracle before authoring fixes.
3. Implement an independent reference. Run the entire required suite, including the controls.
   Deliberately remove the fix and verify that the assertion fails again.
4. Repeat each qualified task ten times on fresh workspaces. Record all instability.
   Quarantine failing fixtures and publish the reason. A retry never erases a scored attempt.
5. Require an independent reviewer to reproduce the result. Revisions changing the prompt,
   grader, reference behavior or environment invalidate comparisons with older runs.

## Proposed ten-task suite

| Task | Observable condition | Representative wrong fix the grader must detect |
|---|---|---|
| List identity | Selection follows stable ID through inserts and deletion | Position or title matching |
| SwiftData upgrade | A seeded older store preserves relationships through a skipped release | Delete and recreate store |
| Actor isolation | Concurrent edits persist without dropped updates under Swift 6 checks | Disable concurrency diagnostics |
| Search cancellation | Older delayed results cannot overwrite the newest query | Cancel a task but still publish a stale value |
| Navigation | Deep link and back navigation work after relaunch | Always show the target regardless of route |
| Accessibility | UI test finds the right actionable element at large Dynamic Type | Add a label to an unrelated view |
| Offline sync | Two retries of one operation produce a single committed effect | Suppress all retries, including pre-commit failures |
| Localization | Dates and plural quantities work across fixed locales and time zones | Hard-code a single language or date |
| App Intent | Synthetic entity resolves and a canceled action leaves state intact | Always return a successful response |
| Stream recovery | Partial generation followed by failure preserves user input | Save incomplete output as final |

## Grader lifecycle

Use an ephemeral runner for each candidate. Prepare an authorized starter-only workspace,
run the bounded agent outside the grader, and stop the agent before mounting evaluation
material. Copy allowlisted source changes to a second clean environment. Reject links,
unexpected files, project settings changes, suppression of tests, and changed dependencies.
Never run agent-authored shell commands as a privileged evaluator. Keep credentials and
network-dependent calls outside the grader. Use a fresh simulator, deterministic storage,
locale, clock and data. Record Xcode build, Swift version, SDK, runtime build, architecture,
selected destination and environment manifest. Discard the workspace and simulator after use.

A passing result requires a successful build, all mandatory tests executed exactly as
declared, zero failures, zero unexpected skips, and intact scope and policy checks. Verify
the result bundle against an external test inventory. Missing results become invalid
runs pending triage. Distinguish broken grading infrastructure from candidate failures
with a reference run under the same image. Treat candidate-caused timeouts as failures.
CI log matching in the initial calibration is temporary and insufficient for scoring
third-party submissions.

## Trial and scoring contract

Record trial ID, date, task revision, starter digest, condition, agent build, exact model ID,
reasoning setting, skill digest, allowed tools, budget, elapsed time, tokens, billed cost
and currency when available, environment ID, candidate digest, tests, outcome, and reason.
Represent unknown costs as missing. Keep private raw traces out of public reports.

For the first pilot use five tasks × two conditions × three fresh attempts = 30 trials.
Randomize condition order within each task using a recorded seed. Hold model, harness,
tool permissions and environment constant. The proposed ceiling is 15 minutes and
a fixed provider-specific token budget per trial, chosen and recorded before running.
Set a monetary cap before any paid run. Terminate when either cap is reached.

Compute eligible successes / eligible trials for each task and condition, then average
the task rates equally. Include policy violations, model timeouts, build and test failures
in the denominator. Publish infrastructure exclusions and missing pairs separately.
Report paired differences, task-level counts, runtime and cost distributions and a
sensitivity analysis counting excluded trials as failures. Use tasks as the resampling
unit if reporting uncertainty. Treat a five-task pilot as descriptive. Never report
best-of-three as one-shot success. Record prior exposure and quote exact scoring conditions.

## Reproducibility and release

Publish synthetic prompts, verified licensing, complete public fixtures, baseline patches,
environment lock, scoring code, redacted results and correction history. Private holdouts
belong in separately permissioned storage. Once revealed, mark them as practice tasks and
rotate them. A public solution can be memorized. The strongest evidence is independent
reproduction on fresh tasks. Review the suite on each major SDK release.
