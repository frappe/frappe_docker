#!/usr/bin/env bash
set -euo pipefail

target=${1:?Expected the release branch}
branch="automation/update-${target}-examples"

python3 .github/scripts/update_example_env.py
python3 .github/scripts/update_pwd.py

if git diff --quiet -- example.env pwd.yml; then
  echo "Examples already use ${ERPNEXT_VERSION}."
  exit 0
fi

git config user.name github-actions[bot]
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
git switch -c "$branch"
git add example.env pwd.yml
git commit -m "chore: use ERPNext ${ERPNEXT_VERSION} in examples"

# The release workflow serializes updates to this automation-owned branch.
if git ls-remote --exit-code origin "refs/heads/${branch}"; then
  git fetch origin "refs/heads/${branch}:refs/remotes/origin/${branch}"
  if ! git diff --quiet "origin/${branch}" HEAD -- example.env pwd.yml; then
    git push --force-with-lease="refs/heads/${branch}:$(git rev-parse "origin/${branch}")" origin "HEAD:refs/heads/${branch}"
  fi
else
  git push origin "HEAD:refs/heads/${branch}"
fi

existing_pr=$(gh pr list --state open --base "$target" --head "$branch" --json number --jq '.[0].number // empty')
if [[ -z "$existing_pr" ]]; then
  gh pr create --base "$target" --head "$branch" \
    --title "chore: update ERPNext examples on ${target}" \
    --body "Use the ERPNext image from the latest successful stable publish on \`${target}\`."
fi
