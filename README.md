# iOS Agent Bench

An open benchmark under development for coding agents working on iOS projects.
The first public calibration task checks whether a list selection survives a reorder.
It exercises Swift model logic on macOS and an iOS simulator. Public solutions are
available for reproducibility. This task carries no held-out performance claim.

## Reproduce the calibration

Use a Mac with Xcode 26 or newer, an installed iPhone simulator and Python 3.
Run from a reviewed checkout.

```sh
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
scripts/calibrate --simulator
```

Expect a deliberate failure on the broken starter followed by three passing
reference tests on macOS and three on the simulator. Omit the flag for the host check.

Read [the task](tasks/list-identity/README.md), [security policy](SECURITY.md)
and [contributor rules](AGENTS.md). Maintained by [Sahin Nisar Raj](https://sahinraj.com).

Visit the [project website](https://sahinraj.github.io/ios-agent-bench/) or see
[the benchmark protocol](docs/PROTOCOL.md) for planned tasks, scoring and release criteria.
