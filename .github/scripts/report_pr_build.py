"""Publish a completed image build as an HTML pull request artifact."""

from __future__ import annotations

import json
import os
import re
import subprocess
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from pathlib import Path
from urllib.parse import quote, urlencode

from build_report import IMAGES, Baseline, Report, Row, render
from image_sizes import (
    ARCHITECTURES,
    GrowthPolicy,
    artifact_name,
    download_report,
    trusted_run,
)

WORKFLOWS = {
    ".github/workflows/core-build-stable.yml": {
        "main": ("v16", "16", "v16_test"),
        "version-15": ("v15", "15", "v15_test"),
    },
    ".github/workflows/core-build-develop.yml": {
        "main": ("Develop", "develop", "test"),
    },
}


def api(endpoint, *, paginate=False, method="GET", body=None):
    command = [
        "gh",
        "api",
        "--method",
        method,
        "-H",
        "X-GitHub-Api-Version: 2026-03-10",
    ]
    if paginate:
        command += ["--paginate", "--slurp"]
    payload = None
    if body is not None:
        command += ["--input", "-"]
        payload = json.dumps(body)
    result = subprocess.run(
        [*command, endpoint],
        input=payload,
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def matching_pull_request(repository, run):
    head_repo = run.get("head_repository")
    if not head_repo or not run.get("head_branch"):
        return None
    head_ref = run["head_branch"]
    query = urlencode(
        {
            "head": f"{head_repo['owner']['login']}:{head_ref}",
            "state": "open",
        }
    )
    # GitHub can omit the PR association in workflow_run, including for fork PRs.
    pulls = api(f"repos/{repository}/pulls?{query}")
    associated = {
        (pull["number"], pull["base"]["ref"]) for pull in run.get("pull_requests", [])
    }
    matches = [
        (pull["number"], pull["base"]["ref"])
        for pull in pulls
        if (pull["head"].get("repo") or {}).get("id") == head_repo["id"]
        and pull["head"]["ref"] == head_ref
        and pull["head"]["sha"] == run["head_sha"]
        and pull["base"]["ref"] in WORKFLOWS[run["path"]]
        and (not associated or (pull["number"], pull["base"]["ref"]) in associated)
    ]
    return matches[0] if len(matches) == 1 else None


def build_step(job):
    return next((step for step in job.get("steps", []) if step["name"] == "Build"), {})


def image_job_name(job):
    # Keep the test job and matrix job names, including for historical runs.
    return " / ".join(job["name"].rsplit(" / ", 2)[-2:])


def build_duration(step):
    if step.get("conclusion") == "skipped" or not (
        step.get("started_at") and step.get("completed_at")
    ):
        return None
    elapsed = datetime.fromisoformat(step["completed_at"]) - datetime.fromisoformat(
        step["started_at"]
    )
    seconds = elapsed.total_seconds()
    return int(seconds) if seconds >= 0 else None


@dataclass(frozen=True)
class Snapshot:
    sizes: dict[str, int] = field(default_factory=dict)
    baseline: dict | None = None
    policy: GrowthPolicy | None = None


def size_values(values):
    if not isinstance(values, dict):
        return {}
    return {
        name: value
        for name, value in values.items()
        if name in IMAGES and type(value) is int and 0 <= value < 2**64
    }


def image_report(
    repository, artifact, run_id, version, arch, attempt
) -> Snapshot | None:
    if not artifact or artifact["expired"] or artifact["size_in_bytes"] > 1024 * 1024:
        return None
    try:
        # Only validated numeric measurements and limits enter the HTML.
        report = download_report(repository, artifact["id"])
        if (report["repo"], report["release_line"], report["arch"]) != (
            "erpnext",
            version,
            arch,
        ) or report["source"]["run_id"] != run_id:
            return None
        source_attempt = report["source"].get("run_attempt")
        if source_attempt is not None and (
            type(source_attempt) is not int or source_attempt != attempt
        ):
            return None
        images = report.get("images")
        if not isinstance(images, dict):
            return None
        sizes = size_values(
            {
                name: image.get("compressed_bytes")
                for name, image in images.items()
                if isinstance(image, dict)
            }
        )
        baseline = report.get("baseline")
        policy = GrowthPolicy.parse(report.get("policy"))
        # Bound untrusted artifact values before computing chart coordinates.
        if policy and max(policy.max_growth_bytes, policy.max_growth_percent) >= 2**64:
            policy = None
        return Snapshot(sizes, baseline if isinstance(baseline, dict) else None, policy)
    except (KeyError, TypeError, ValueError, zipfile.BadZipFile):
        return None


def report_rows(repository, run, branch):
    _, version, job_prefix = WORKFLOWS[run["path"]][branch]
    endpoint = f"repos/{repository}/actions/runs/{run['id']}"
    jobs = {}
    for page in api(f"{endpoint}/jobs?filter=all&per_page=100", paginate=True):
        for job in page["jobs"]:
            # A failed-job rerun retains successful jobs from earlier attempts.
            name = image_job_name(job)
            previous = jobs.get(name, {})
            if (
                previous.get("run_attempt", 0)
                < job["run_attempt"]
                <= run["run_attempt"]
            ):
                jobs[name] = job
    # When the PR association is unavailable, the job names also guard against
    # reporting a run that tested a different release line.
    if not any(name.startswith(f"{job_prefix} / ") for name in jobs):
        return
    artifacts = {
        artifact["name"]: artifact
        for page in api(f"{endpoint}/artifacts?per_page=100", paginate=True)
        for artifact in page["artifacts"]
    }

    @cache
    def baseline_run(run_id):
        previous = api(f"repos/{repository}/actions/runs/{run_id}")
        if trusted_run(previous, repository, run["path"], run["id"], branch=branch):
            return previous
        return None

    @cache
    def baseline_jobs(run_id, attempt):
        endpoint = f"repos/{repository}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
        return {
            image_job_name(job): job
            for page in api(endpoint, paginate=True)
            for job in page["jobs"]
        }

    def baseline_measurements(baseline, job_name):
        run_id = (baseline or {}).get("run_id")
        if type(run_id) is not int or not 0 < run_id < run["id"]:
            return None
        previous = baseline_run(run_id)
        if previous is None:
            return None

        attempt = baseline.get("run_attempt")
        if attempt is None and previous["run_attempt"] == 1:
            attempt = 1  # Reports from before attempt tracking.
        duration = None
        if type(attempt) is int and 0 < attempt <= previous["run_attempt"]:
            job = baseline_jobs(run_id, attempt).get(job_name, {})
            duration = build_duration(build_step(job))
        url = f"https://github.com/{repository}/actions/runs/{run_id}"
        return Baseline(url, size_values(baseline.get("sizes")), duration)

    for arch in ARCHITECTURES:
        job_name = f"{job_prefix} / Build ({arch})"
        job = jobs.get(job_name, {})
        step = build_step(job)
        snapshot = None
        if step.get("conclusion") == "success":
            name = artifact_name("erpnext", version, arch, attempt=job["run_attempt"])
            snapshot = image_report(
                repository,
                artifacts.get(name),
                run["id"],
                version,
                arch,
                job["run_attempt"],
            )
        snapshot = snapshot or Snapshot()
        yield Row(
            arch=arch,
            conclusion=job.get("conclusion"),
            duration=build_duration(step),
            sizes=snapshot.sizes,
            baseline=baseline_measurements(snapshot.baseline, job_name),
            policy=snapshot.policy,
        )


@dataclass(frozen=True, order=True)
class RunVersion:
    run_id: int
    attempt: int

    def stamp(self, body):
        return f"<!-- image-build-report:{self.run_id}:{self.attempt} -->\n{body}"

    @classmethod
    def read(cls, body):
        match = re.match(
            r"<!-- image-build-report:([1-9][0-9]*):([1-9][0-9]*) -->", body or ""
        )
        if not match:
            raise ValueError("Cannot verify existing build artifact version")
        return cls(int(match[1]), int(match[2]))


def publish_report(repository, number, run, label, body):
    endpoint = f"repos/{repository}/pulls/{number}/artifacts"
    name = f"{label} image builds"
    version = RunVersion(run["id"], run["run_attempt"])
    body = version.stamp(body)
    # Completion events for the same commit can arrive out of order.
    query = urlencode({"commit_oid": run["head_sha"], "per_page": 100})
    for page in api(f"{endpoint}?{query}", paginate=True):
        for artifact in page:
            if (
                artifact["name"] != name
                or (artifact.get("creator") or {}).get("login") != "github-actions[bot]"
                or artifact["commit_oid"] != run["head_sha"]
            ):
                continue
            existing = artifact.get("body")
            if existing == body or RunVersion.read(existing) > version:
                return
    api(
        f"{endpoint}/{quote(name)}",
        method="PUT",
        body={"type": "embedded_html", "body": body, "commit_oid": run["head_sha"]},
    )


def report_run(repository, run):
    workflow = WORKFLOWS.get(run["path"])
    if not workflow or run["event"] != "pull_request":
        return
    match = matching_pull_request(repository, run)
    if match is None:
        return
    number, branch = match
    label, _, _ = workflow[branch]
    rows = tuple(report_rows(repository, run, branch))
    if rows:
        report = Report(
            label=label,
            branch=branch,
            url=f"https://github.com/{repository}/actions/runs/{run['id']}/attempts/{run['run_attempt']}",
            sha=run["head_sha"],
            conclusion=run["conclusion"],
            rows=rows,
        )
        publish_report(repository, number, run, label, render(report))


def main():
    event = json.loads(
        Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")
    )
    report_run(os.environ["GITHUB_REPOSITORY"], event["workflow_run"])


if __name__ == "__main__":
    main()
