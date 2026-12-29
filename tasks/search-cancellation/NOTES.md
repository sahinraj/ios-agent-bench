# Evaluator notes

This is public practice material. It is not a qualified benchmark task, and the prompt,
grader and solution can all have been seen before. Do not export this file to a candidate.

- **Delays are not graded.** A solution that waits briefly before sending its request can
  pass. The prompt makes no promise about when the request is sent.
- **Early completion is only partly graded.** A returned task that does not own its
  request fails. One that owns it but finishes first can pass. Tests for late results wait
  for the replaced call's task, so such a task could also hide a late overwrite. A change
  to `state` after the newest call's task finishes can be missed too.
- **Only the model is tested,** not a search field or any other UI.
- **`check.py` checks these fixtures only.** Score submissions with a grader that reads
  the xcresult bundle, compares it with a reference run and isolates the candidate.
- **Results belong to one environment.** On a simulator, `check.py` uses only the runtime
  in `task.json`, or a patch release of it, and stops if neither is installed. Report macOS
  and Linux results separately.
- **Linux results are a development check.** They come from the log, without an xcresult.
