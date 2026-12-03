# Contribution Guidelines

Before publishing a PR, run the checks relevant to your change. Test Docker builds locally when changing images or container behavior; for documentation changes, follow the [documentation contribution guide](docs/11-how-to/01-contribute-documentation.md#check-the-documentation).

On each PR that contains changes relevant to Docker builds, images are being built and tested in our CI (GitHub Actions).

> :evergreen_tree: Please be considerate when pushing commits and opening PR for multiple branches, as the process of building images uses energy and contributes to global warming.

## Choose a target branch

Open general PRs against `main`. Target `version-15` directly for changes
specific to Frappe v15.

If a change on `main` also belongs on v15, add `backport-v15` before merging the
PR. The backport workflow opens a linked PR targeting `version-15`. If you add
the label after merging, run **Core / Backport v15** on `main` and enter the PR
number. Open a manual backport PR when the patch conflicts with the v15 recipe.

See the [supported release branches](docs/12-reference/01-repository-versioning-policy.md#supported-release-branches)
for the maintenance window and the next major transition.

## Pull Request Process

1. Run the relevant local checks before submitting
2. Follow conventional commit format
3. Update documentation if needed
4. Ensure all pre-commit checks pass
5. Reference related issues in PR description

## Commit Message Convention

We recommend [Conventional Commits](https://www.conventionalcommits.org/) for clear and semantic commit history.

Format: `<type>(<scope>): <description>`

**Types:**

- `feat`: New feature
- `fix`: Bug fix
- `docs`: Documentation changes
- `style`: Code style changes (formatting, missing semicolons, etc.)
- `refactor`: Code refactoring
- `test`: Adding or updating tests
- `chore`: Maintenance tasks (dependencies, build config, etc.)
- `ci`: CI/CD changes

**Examples:**

```
chore(deps): bump wkhtmltopdf version
fix(ci): correct buildx cache configuration
docs(contributing): add conventional commits guidelines
```

## Branch Naming

- `feature/<description>` - New features
- `fix/<description>` - Bug fixes
- `docs/<description>` - Documentation updates

## Lint

We use `pre-commit` framework to lint the codebase before committing.
First, you need to install pre-commit with pip:

```shell
pip install pre-commit
```

Also you can use brew if you're on Mac:

```shell
brew install pre-commit
```

To setup _pre-commit_ hook, run:

```shell
pre-commit install
```

To run all the files in repository, run:

```shell
pre-commit run --all-files
```

## Build

We use [Docker Buildx Bake](https://docs.docker.com/engine/reference/commandline/buildx_bake/). To build the images, run command below:

```shell
FRAPPE_VERSION=... ERPNEXT_VERSION=... docker buildx bake <targets>
```

Available targets can be found in `docker-bake.hcl`.

## Test

We use [pytest](https://pytest.org) for our integration tests.

Install Python test requirements:

```shell
python3 -m venv venv
source venv/bin/activate
pip install -r requirements-test.txt
```

Run pytest:

```shell
pytest
```

## Detailed Guidelines

A detailed form management guidelines are available in the [Fork Management](./docs/11-how-to/08-fork-management.md)

## Container Changes

New Compose overrides must be included in the validation registry at `tests/compose-configs.json`. Follow [Validate container changes](docs/11-how-to/10-validate-container-changes.md) for local checks and the steps to register an override.

## Documentation

Documentation lives in `docs/`. The public VitePress site is built from `main`
and focuses on the current stable Frappe major. Document v15-specific changes on
`version-15` alongside the recipes they describe. Follow [Diataxis](https://diataxis.fr/start-here/)
to choose a page's purpose. The repository uses these four categories, in this order:

| Category      | Reader need                                                | Location               |
| ------------- | ---------------------------------------------------------- | ---------------------- |
| Tutorials     | Learn by completing a guided exercise with a clear outcome | `docs/10-tutorials/`   |
| How-to Guides | Accomplish a specific task using existing knowledge        | `docs/11-how-to/`      |
| Reference     | Look up precise facts, settings, interfaces, or defaults   | `docs/12-reference/`   |
| Explanation   | Understand concepts, relationships, and design choices     | `docs/13-explanation/` |

### Placement rules

- Choose the category by the reader's purpose, rather than the topic, audience, or format. Tables, code examples, and factual descriptions can support any category.
- Keep one primary purpose per page. Split substantial sections that serve different needs and check the purpose of each resulting page. Short prerequisites, examples, and supporting context can stay with the page they help.
- Use descriptive kebab-case names with numeric prefixes, following the existing folders and files. The sidebar uses these prefixes to order pages and categories.

For Markdown, frontmatter, links, images, and CI requirements, follow [Contribute to the documentation](docs/11-how-to/01-contribute-documentation.md). Update documentation alongside feature and fix PRs whenever behavior changes.

## Repository versioning policy

Follow the [repository versioning policy](docs/12-reference/01-repository-versioning-policy.md). Flag compatibility changes in your PR, including deployment or runtime impacts and build-tool minimum increases. Maintainers decide release versions.

# Frappe and ERPNext updates

Upstream releases and the weekly stable refresh enter through `main`. The v16
build runs on `main` and the v15 build runs on `version-15`. See the
[stable release triggers](docs/13-explanation/07-github-actions-image-workflows.md#stable-release-triggers)
for when each branch tests and publishes images.

# Maintenance

In case of new release of Debian. e.g. bookworm to trixie. Change following files:

- `images/production/Containerfile` and `images/custom/Containerfile`: Change the files to use new debian release, make sure new python version tag that is available on new debian release image. Make sure apt-get packages and wkhtmltopdf version are also upgraded accordingly.
- `images/bench/Dockerfile`: Change the files to use new debian release. Make sure apt-get packages and wkhtmltopdf version are also upgraded accordingly.

Follow the [supported release branch policy](docs/12-reference/01-repository-versioning-policy.md#supported-release-branches)
when adopting a new stable Frappe major and updating the workflow routing.

## GitHub Actions conventions

Workflow files must live directly in `.github/workflows`. Use these conventions when adding or editing workflows:

- File names: kebab-case, following `<area>-<action>-<subject>.yml`, for example `core-build-test-images.yml` or `app-build-image.yml`.
- Workflow `name` values: a short area and title, for example `Core / Build and Test Images`, `App / Build Image`, or `Docs / Publish Site`.
- Custom input names, job IDs, and step IDs: snake_case where practical, for example `app_name` and `frappe_ref`.
- Environment variables: UPPER_SNAKE_CASE, for example `FRAPPE_IMAGE_PREFIX` and `PYTHON_VERSION`.
