---
title: Image Build and Release Pipeline
---

# Image build and release pipeline

The image pipeline separates shared core images from downstream app images. This page explains how building, testing, and publishing those images fit together.

For caller instructions, see [Build app images with GitHub Actions](../11-how-to/09-build-app-images-with-github-actions.md). The [app build workflow reference](../12-reference/02-app-build-workflow.md) defines the caller inputs, secrets, and permissions.

## Stable release lines

Each stable release uses the Docker files, workflows, and tests from its own
branch. The default branch handles upstream dispatches and the weekly
image refresh. It dispatches v15 with `ref: version-15` and handles v16 on `main`.

The stable workflow builds and tests the proposed merge when a v15 PR changes
core image recipes, Compose config, or integration tests. Lint runs on every v15
PR. A stable branch run resolves the latest Frappe and ERPNext tags and builds
and publishes after tests pass. The weekly refresh can pick up updated base
images and dependencies while the app tags stay the same. Publishing and
example updates use the versions resolved by that run.

To refresh v15 independently, run **Core / Build Stable** on `version-15`.

The example updater opens a PR on the release branch. Enable GitHub Actions
to create PRs or supply a repository bot token as `RELEASE_PR_TOKEN`. The token
must be able to push the example update branch and open a pull request.

## Workflow roles

The current workflow layout is:

- `.github/workflows/core-build-develop.yml`
- `.github/workflows/core-build-stable.yml`
- `.github/workflows/core-build-test-images.yml`
- `.github/workflows/core-publish-images.yml`
- `.github/workflows/app-build-image.yml`

`core-build-develop.yml` and `core-build-stable.yml` are orchestration workflows.
They decide when the core image pipeline runs.

`core-build-test-images.yml` is the reusable workflow that:

- resolves the image versions for the requested release line
- builds the shared core images into a local registry
- compares image growth with a successful earlier build on the target branch
- scans the locally built images with Trivy
- runs the test suite against those images

The existing architecture matrix uses matching native runners and selects the
same platform for Bake, Trivy, and the CI Compose services. This keeps builds,
scans, tests, and size reports aligned with each job's intended architecture.

On `version-15`, `core-publish-images.yml` rebuilds the resolved application
versions in parallel on native amd64 and arm64 runners. Each build has a
90-minute limit and pushes its images by digest. The publish job applies release
tags after checking that both architectures contain the same Frappe and
ERPNext revisions and that each image has an SBOM and provenance. It publishes
`erpnext`, `base`, and `build` to Docker Hub and `base` and `build` to GHCR.

The `base` and `build` images use the same Frappe Framework release tag on both
registries. The `erpnext` image uses the ERPNext release tag.

`app-build-image.yml` is the reusable workflow that downstream repositories call to:

- create an `apps.json` file from the caller's app repository and ref
- build `images/layered/Containerfile`
- consume existing `base` and `build` images
- install the requested app into the final image
- optionally push the final app image to the caller's registry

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
