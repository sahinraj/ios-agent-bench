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
[Pilot scoring](scorer/README.md) explains how recorded trials become a report.

## Website deployment

The static site in `docs/` deploys via [`.github/workflows/pages.yml`](.github/workflows/pages.yml)
using only scoped `GITHUB_TOKEN` permissions (`contents: read`, `pages: write`,
`id-token: write`) with no personal access token.

1. **One-time owner setup:** In **Settings → Pages → Build and deployment**, set
   **Source** to **GitHub Actions** before the first deployment (`configure-pages`
   does not pass `enablement: true`).
2. **Initial deploy:** Merge changes on `main` (or run **Actions → Deploy Pages →
   Run workflow**). Optionally set the repository homepage URL to
   `https://sahinraj.github.io/ios-agent-bench/`.
3. **Deployment smoke test:** After the workflow succeeds, confirm the site and
   assets return HTTP 200:

   ```sh
   for path in "" styles.css app.js favicon.svg; do
     curl -fsSI "https://sahinraj.github.io/ios-agent-bench/${path}" | head -n 1
   done
   ```

   Then load `https://sahinraj.github.io/ios-agent-bench/` in a browser and confirm
   no console errors, working calibration/task tabs and simulators, theme toggle,
   and links to `https://sahinraj.com`.

### Verify the live merge checks

After applying a reviewed change to `.github/rules/main.json`, check the effective rules on the default branch:

```sh
gh api repos/sahinraj/ios-agent-bench/rules/branches/main \
  --jq '.[] | select(.type == "required_status_checks") | .parameters.required_status_checks[] | [.context, .integration_id] | @tsv'
```

Confirm that **All suites** appears with GitHub Actions integration ID **15368**. If it is missing, add that check to the active default-branch ruleset in GitHub, preserve its other checks, and repeat the query. The checked-in rule and the landing script cannot enforce this check on merges made directly through GitHub until the live rule includes it.
