---
title: Image Size Checks
---

# Automatic image size checks

The reusable core build and test workflow checks image growth before integration
tests and dependent publishing jobs. This reference describes its measurements,
policy, baseline selection, and reports. For the pipeline design, see the
[image build and publish pipeline](../13-explanation/07-github-actions-image-workflows.md).

## Measurements and coverage

| Property       | Value                                                                                                            |
| -------------- | ---------------------------------------------------------------------------------------------------------------- |
| Images         | `base`, `build`, and `erpnext`, measured separately                                                              |
| Release lines  | `15`, `16`, and `develop`                                                                                        |
| Architectures  | `linux/amd64` and `linux/arm64`, with separate baselines                                                         |
| Size metric    | Sum of compressed filesystem layer sizes from the registry manifest                                              |
| Included bytes | Every filesystem layer, including inherited base layers                                                          |
| Excluded bytes | Image configuration, manifests, and attestations                                                                 |
| Layer count    | Reported for information; does not independently cause failure                                                   |
| Data source    | The local CI registry's manifests and image configuration; no filesystem blob download or second reference build |

Shared base layers are included in each image's measurement. The metric does not
represent Docker's local disk usage or the bytes needed by a host that already has
some layers cached.

Comparisons cover the `base`, `build`, and `erpnext` images already built by core
CI. Custom and layered image builds are outside this check's coverage.

## Growth policy

Limits are configured in `.github/image-size-policy.json`:

| Key                  | Default     | Meaning                                    |
| -------------------- | ----------- | ------------------------------------------ |
| `max_growth_percent` | `5`         | Percentage growth over the baseline        |
| `max_growth_bytes`   | `104857600` | Absolute growth over the baseline: 100 MiB |

A build fails when growth exceeds **both** limits for any measured image.
Equality with a limit is permitted. For example, growth from 1,000 MiB to 1,200 MiB
fails; growth from 1,000 MiB to 1,100 MiB does not exceed the absolute limit.

Both limits must be numeric, at least zero and strictly less than 2⁶⁴.
The size check and the reporter apply the same validation.

### Accept image growth for one run

In GitHub Actions, open a stable or develop build workflow, choose **Run workflow**
on `main`, and enable **Allow images to exceed size limits for this run on main**.

The size check records growth above the limits as a warning and marks it
**Accepted** in the job summary for every affected image, release line, and
architecture in the run. Measurements must still succeed, and integration tests
must pass before publishing. Automatic runs continue to enforce the limits.

After a successful run, its size report becomes eligible as the baseline for the
same workflow. Use **Core / Build Stable** or **Core / Build Develop** to update
the baseline for the corresponding automated builds.

## Baseline selection

Baseline candidates are reports from earlier workflow runs. A candidate must meet
all these conditions:

- The entire workflow run completed successfully on the branch that owns the
  release line (`version-15` for v15, `main` for v16 and develop).
- The run belongs to the same repository and uses the same calling workflow.
- The event is `push`, `repository_dispatch`, `schedule`, or `workflow_dispatch`.
- Reports for both architectures exist and have not expired.
- The report matches the requested image type, release line, and architecture.

PR reports and failed or incomplete runs are excluded, even if they uploaded
measurements. Lookup examines up to 500 recent baseline artifacts and selects by
workflow run ID, so an older run finishing late does not replace a newer successful
baseline.

Successful image builds triggered by relevant branch pushes, upstream releases,
and scheduled builds make new reports eligible automatically. GitHub Actions
stores the measurements as artifacts and updates the baseline automatically.

### Initial rollout and expiration

Reports are retained for 90 days. When no eligible retained baseline exists, CI
reports sizes without a numerical comparison. The next successful build on the
release branch supplies a baseline automatically.

API and download failures fail the check rather than silently discarding an
existing baseline.

## Version selection

PR builds use the Frappe and ERPNext tags recorded in the selected baseline.
Builds on `main` and `version-15` resolve the latest application versions.

When recorded build inputs change, the summary shows the previous and current
values; growth limits still apply. Moving `develop` refs, mutable base images, and
unpinned dependencies can affect sizes even when the recorded inputs match.

## Reports

Once measurements have been collected, the workflow uploads `report.json`,
including when the size check or a later step fails.

| Run type     | Artifact name                                                           |
| ------------ | ----------------------------------------------------------------------- |
| Branch build | `image-sizes-<repo>-<release-line>-<architecture>`                      |
| Pull request | `image-sizes-pr-<repo>-<release-line>-<architecture>-attempt-<attempt>` |

For the existing core matrix, `<repo>` is `erpnext`. Each report records its source
commit and workflow run, architecture, application and build versions, image
sizes, layer digests, sizes, and instruction history.

The job summary contains the baseline, current size, absolute and percentage
changes, layer counts, results, and the ten largest layers per image with their
build instructions. Failed runs retain their reports for review but cannot become
baselines.

### Pull request reports

Open the **Artifacts** tab on a pull request to view the HTML reports for the
commit under review. Stable builds update **v16 image builds** on PRs targeting
`main` and **v15 image builds** on PRs targeting `version-15`. Develop builds on
PRs targeting `main` update **Develop image builds** separately.

Each architecture shows the build-and-test job status, a link to the recorded
baseline attempt on the target branch, Docker Bake time, and compressed sizes for
Base, Build, and ERPNext. The report shows the current value, baseline, and
absolute and percentage changes when available. A dash indicates missing data.

The reporter reads baseline sizes directly from the successful target-branch
run's artifact for the release line and architecture. It checks that the
artifact belongs to the recorded attempt. If the artifact expired or a rerun
replaced it, the report omits unverified comparisons and keeps available
measurements and timings.

Size bars share a scale across the report. The solid line marks zero change.
The dashed line marks the larger of the two growth limits for that image. A red
segment shows how far growth exceeded the limit. Bake time is informational.
The reporter uses only the growth policy recorded in `report.json`. If that
policy is missing or invalid, the report still shows available baseline links,
timings, and size changes. It omits the limit marker and verdict for those
measurements.

The green badge requires a complete set of comparisons with recorded limits.
Partial coverage shows how many images were checked. Any violation takes
precedence over the coverage warning.

Failed builds retain any available measurements. If an artifact download fails,
rerun **Core / Report PR Build** to retry publishing the report. For the same
build attempt, the reporter skips identical reports and updates that would lose
any previously reported result. A new build attempt can replace an older one
even if the new build failed before collecting all measurements.

Rerunning **Resolve Versions** starts a fresh set of measurements. If that
job fails, the report omits earlier build results. Rerunning only a failed
architecture keeps the successful sibling's measurements.

If the tab is missing, see [GitHub's pull request artifacts guide](https://docs.github.com/en/pull-requests/how-tos/review-pull-requests/adding-artifacts-to-a-pull-request).

## Publishing boundary

The publishing workflow rebuilds images after the test workflow. Size reports
describe the tested images rather than verify every published digest. See the
[core publishing flow](../13-explanation/07-github-actions-image-workflows.md#current-flow)
for how those stages relate.
