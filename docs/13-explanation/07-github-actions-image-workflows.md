---
title: Image Build and Release Pipeline
---

# Image build and release pipeline

The image pipeline separates shared core images from downstream app images. This page explains how building, testing, and publishing those images fit together.

For caller instructions, see [Build app images with GitHub Actions](../11-how-to/09-build-app-images-with-github-actions.md). The [app build workflow reference](../12-reference/02-app-build-workflow.md) defines the caller inputs, secrets, and permissions.

## Stable release lines

The [supported release branches](../12-reference/01-repository-versioning-policy.md#supported-release-branches)
are `main` for v16 and `version-15` for v15. Each branch has its own **Core /
Build Stable** workflow and runs with that branch's Containerfiles, Bake
definitions, Compose files, and tests.

### Stable release triggers

The PR and push path filters cover core image recipes, Compose files, Bake
definitions, tests, and related CI files.

| Trigger                                                                            | Where it runs and what it does                                                                                                                                                                                                           |
| ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| PR targeting `main` or `version-15` with changes that match the image path filters | **Core / Build Stable** builds and tests the proposed merge for the target branch's release line.                                                                                                                                        |
| Push to either release branch with changes that match the image path filters       | **Core / Build Stable** builds, tests, and publishes that branch's release line.                                                                                                                                                         |
| Frappe or ERPNext release                                                          | The upstream dispatch enters through **Legacy / Build Stable** on `main`, which calls **Core / Build Stable** on `main`. The core workflow also accepts `repository_dispatch`. It runs v16 on `main` and dispatches v15 on `version-15`. |
| Weekly stable refresh                                                              | **Core / Build Stable** runs on `main` on Sundays at 03:47 UTC. It runs v16 on `main` and dispatches v15 on `version-15`.                                                                                                                |
| Manual **Core / Build Stable** run                                                 | Select `main` to run both release lines, or `version-15` to refresh v15 independently.                                                                                                                                                   |

The v15 dispatch runs alongside the v16 workflow call on `main`. It can
request a build on `version-15` while v16 is queued. Each branch serializes its
own builds and publishing jobs.

Release runs publish after tests pass. The weekly refresh picks up current
base images and install-time dependencies even when the app tags stay the same.

The v15 publisher updates its examples through a PR. The example updater and
backport job use `RELEASE_PR_TOKEN` if present, or the built-in token when the
repository permits GitHub Actions to open PRs. The token needs repository
contents and pull-request write access.

## Other workflow triggers

| Workflow                                | Where it runs and what triggers it                                                                                                                                                                           |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Core / Build Develop**                | Runs on `main` on Mondays at 03:17 UTC or by manual dispatch, including through **Legacy / Build Develop**. Eligible builds publish develop images. PRs to `main` that match its path filters run the tests. |
| **Core / Build Bench**                  | Runs on `main` daily at 00:00 UTC and by manual dispatch to test and publish the shared Bench image. Matching PRs to either release branch test Bench. Manual runs on `version-15` also run the test build.  |
| **Core / Report PR Build**              | Runs from `main` after a stable PR build completes on either branch. It posts the tested release line's image sizes and timings on the PR.                                                                   |
| **Core / Backport v15**                 | A push to `main` checks newly merged PRs for the `backport-v15` label and opens a PR against `version-15`. Maintainers can run it manually on `main` with a merged, labeled PR number.                       |
| **Lint**                                | Runs on pushes to and PRs targeting `main` or `version-15`, using the corresponding branch's lint workflow.                                                                                                  |
| **Docs / Publish Site**                 | PRs targeting `main` that change the docs or site workflow run a site build, as do merge-queue checks. Matching pushes to `main` build and deploy the public site. Run manual site deployments from `main`.  |
| **Dependabot**                          | Reads its configuration from `main`. The v15 entries open weekly version updates for GitHub Actions and Compose proxy images against `version-15`.                                                           |
| **Mark stale issues and pull requests** | Runs daily from `main` at 00:00 UTC.                                                                                                                                                                         |

## Workflow roles

The current workflow layout is:

- `.github/workflows/core-build-develop.yml`
- `.github/workflows/core-build-stable.yml`
- `.github/workflows/core-build-stable-v16.yml`
- `.github/workflows/core-build-test-images.yml`
- `.github/workflows/core-publish-images.yml`
- `.github/workflows/app-build-image.yml`

`core-build-develop.yml` and `core-build-stable.yml` are orchestration workflows.
They decide when the core image pipeline runs. On `main`, the stable entry
point calls `core-build-stable-v16.yml` to test and publish v16, then update the
deployment examples and Helm chart.

`core-build-test-images.yml` is the reusable workflow that:

- resolves the image versions for the requested release line
- builds the shared core images into a local registry
- compares image growth with a successful earlier build on the target branch
- scans the locally built images with Trivy
- runs the test suite against those images

The existing architecture matrix uses matching native runners and selects the
same platform for Bake, Trivy, and the CI Compose services. This keeps builds,
scans, tests, and size reports aligned with each job's intended architecture.

On `main`, `core-publish-images.yml` rebuilds the resolved application versions
in parallel on native amd64 and arm64 runners. Each build has a 90-minute limit
and pushes its images by digest. The workflow applies release tags after
checking that both architectures contain the same Frappe and ERPNext revisions
and that each image has an SBOM and provenance. It publishes `erpnext`, `base`,
and `build` to Docker Hub and `base` and `build` to GHCR.

If publishing stops because `develop` moved after the run started, start a fresh
workflow run to capture the current Frappe and ERPNext revisions. The publish
job checks the branch tips again before updating the floating tags. It records
the original workflow run on those tags so an older retry cannot replace a
newer publication even when the app revisions match.

The `base` and `build` images use the same Frappe Framework release tag on both
registries. The `erpnext` image uses the ERPNext release tag.

`app-build-image.yml` is the reusable workflow that downstream repositories call to:

- create an `apps.json` file from the caller's app repository and ref
- build `images/layered/Containerfile`
- consume existing `base` and `build` images
- install the requested app into the final image
- optionally push the final app image to the caller's registry

The downstream workflow decides when to call it. The official builder selects
`version-15` for v15 image tags and `main` for other tags unless the caller
specifies a builder ref. See the [app build workflow reference](../12-reference/02-app-build-workflow.md)
for the supported inputs.

## Current flow

The current structure is:

```text
core orchestration
  -> core build and test
  -> core publish

downstream app workflow
  -> consume published base and build
  -> install app
  -> publish final app image
```

Current Mermaid overview:

```mermaid
flowchart TD
    subgraph Core["Core image flow"]
        A[core-build-develop.yml or core-build-stable.yml]
        B[core-build-test-images.yml]
        C[Resolve versions]
        D[Build local test images]
        P[Check image growth and layers]
        E[Scan images with Trivy]
        F[Run pytest]
        G[core-publish-images.yml]
        H[Push Docker Hub: erpnext, base, build]
        O[Push GHCR: base, build]

        A --> B
        B --> C
        C --> D
        D --> P
        P --> E
        E --> F
        F --> G
        G --> H
        G --> O
    end

    subgraph App["Downstream app flow"]
        I[Downstream repo workflow]
        J[app-build-image.yml]
        K[Create apps.json]
        L[Build images/layered/Containerfile]
        M[Install app]
        N[Push final app image]

        I --> J
        J --> K
        K --> L
        L --> M
        M --> N
    end

    H --> J
    O --> J
```

More concretely:

```text
core-build-test-images.yml
  -> resolves frappe and erpnext tags
  -> builds images into a local CI registry
  -> checks image growth and reports the largest layers
  -> scans the locally built images with Trivy
  -> runs tests

core-publish-images.yml
  -> pushes Docker Hub: erpnext, base, build
  -> pushes GHCR: base, build

app-build-image.yml
  -> pulls:
     - <prefix>/base:<frappe_ref>
     - <prefix>/build:<frappe_ref>
  -> installs app from app_repo + app_ref
  -> pushes final image_name:image_tag
```

## Image size regressions

An image can pass integration tests while carrying an unnecessary second copy of
its application files. A permission change after copying the bench into the
runtime image can add its files to another layer. Counting layers alone does not
show how much data each instruction adds.

The core pipeline therefore compares compressed layer sizes with a report from a
successful earlier run on the target branch and shows the largest layers with their build
instructions. Reusing measurements from existing builds keeps the comparison
automatic without adding a second reference build. PR and failed-run reports
cannot become baselines. Release lines and architectures have separate baselines,
and PR builds reuse their baseline's application tags to reduce unrelated changes.

The [image size check reference](../12-reference/06-image-size-checks.md) describes
thresholds, reports, baseline selection, and coverage for the existing core builds.

Publishing is a separate build after the tests. Size reports describe the tested
images; they do not verify that every published digest is identical to the tested
one.
