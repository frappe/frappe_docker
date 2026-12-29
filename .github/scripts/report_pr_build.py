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
class BaselineRef:
    run_id: int
    attempt: int | None

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict) or type(data.get("run_id")) is not int:
            return None
        attempt = data.get("run_attempt")
        if attempt is not None and type(attempt) is not int:
            return None
        return cls(data["run_id"], attempt)


@dataclass(frozen=True)
class Snapshot:
    sizes: dict[str, int] = field(default_factory=dict)
    baseline: BaselineRef | None = None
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
    repository, artifact, run_id, version, arch, attempt, *, require_attempt=False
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
        if (require_attempt or source_attempt is not None) and (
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
        return Snapshot(
            sizes,
            BaselineRef.parse(report.get("baseline")),
            GrowthPolicy.parse(report.get("policy")),
        )
    except (KeyError, TypeError, ValueError, zipfile.BadZipFile):
        return None


def current_jobs(pages, job_prefix, attempt):
    """Keep only jobs for this release and the current set of resolved versions."""
    jobs = {}
    for page in pages:
        for job in page["jobs"]:
            name = image_job_name(job)
            if not name.startswith(f"{job_prefix} / "):
                continue
            previous = jobs.get(name, {}).get("run_attempt", 0)
            if previous < job["run_attempt"] <= attempt:
                jobs[name] = job

    # A full rerun can skip the entire matrix before GitHub names individual
    # architectures. A failed-job-only rerun can still reuse a successful sibling.
    resolved = jobs.get(f"{job_prefix} / Resolve Versions", {}).get("run_attempt", 1)
    return {name: job for name, job in jobs.items() if job["run_attempt"] >= resolved}


def attempt_url(repository, run_id, attempt):
    return f"https://github.com/{repository}/actions/runs/{run_id}/attempts/{attempt}"


def report_rows(repository, run, branch):
    _, version, job_prefix = WORKFLOWS[run["path"]][branch]
    endpoint = f"repos/{repository}/actions/runs/{run['id']}"
    pages = api(f"{endpoint}/jobs?filter=all&per_page=100", paginate=True)
    jobs = current_jobs(pages, job_prefix, run["run_attempt"])
    # When the PR association is unavailable, the job names also guard against
    # reporting a run that tested a different release line.
    if not jobs:
        return

    @cache
    def artifacts_for(run_id):
        url = f"repos/{repository}/actions/runs/{run_id}/artifacts?per_page=100"
        return {
            artifact["name"]: artifact
            for page in api(url, paginate=True)
            for artifact in page["artifacts"]
        }

    @cache
    def baseline_run(run_id):
        previous = api(f"repos/{repository}/actions/runs/{run_id}")
        if previous["id"] == run_id and trusted_run(
            previous, repository, run["path"], run["id"], branch=branch
        ):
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

    def baseline_measurements(ref, arch, job_name):
        if ref is None or not 0 < ref.run_id < run["id"]:
            return None
        previous = baseline_run(ref.run_id)
        if previous is None:
            return None
        latest = previous["run_attempt"]
        attempt = ref.attempt
        if attempt is None and latest == 1:
            attempt = 1  # Unambiguous for reports predating attempt tracking.
        if attempt is None or not 0 < attempt <= latest:
            return None

        job = baseline_jobs(ref.run_id, attempt).get(job_name, {})
        duration = build_duration(build_step(job))
        # Branch artifacts are overwritten on reruns. Never substitute sizes
        # from a different attempt or the copy in the untrusted PR report.
        artifact = artifacts_for(ref.run_id).get(
            artifact_name("erpnext", version, arch)
        )
        snapshot = image_report(
            repository,
            artifact,
            ref.run_id,
            version,
            arch,
            attempt,
            require_attempt=latest > 1,
        )
        url = attempt_url(repository, ref.run_id, attempt)
        return Baseline(url, snapshot.sizes if snapshot else {}, duration)

    for arch in ARCHITECTURES:
        job_name = f"{job_prefix} / Build ({arch})"
        job = jobs.get(job_name, {})
        step = build_step(job)
        snapshot = None
        if step.get("conclusion") == "success":
            name = artifact_name("erpnext", version, arch, attempt=job["run_attempt"])
            snapshot = image_report(
                repository,
                artifacts_for(run["id"]).get(name),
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
            baseline=baseline_measurements(snapshot.baseline, arch, job_name),
            policy=snapshot.policy,
        )


@dataclass(frozen=True)
class Publication:
    run_id: int
    attempt: int
    coverage: frozenset[str] | None

    def stamp(self, body):
        fields = "" if self.coverage is None else ":" + ",".join(sorted(self.coverage))
        return (
            f"<!-- image-build-report:{self.run_id}:{self.attempt}{fields} -->\n{body}"
        )

    @classmethod
    def read(cls, body):
        match = re.match(
            r"<!-- image-build-report:([1-9][0-9]*):([1-9][0-9]*)(?::([a-z0-9.,]*))? -->",
            body or "",
        )
        if not match:
            raise ValueError("Cannot verify existing build artifact version")
        fields = match[3]
        coverage = (
            None if fields is None else frozenset(fields.split(",") if fields else ())
        )
        return cls(int(match[1]), int(match[2]), coverage)

    def can_replace(self, previous):
        version = self.run_id, self.attempt
        prior = previous.run_id, previous.attempt
        if version != prior:
            return version > prior
        # Older markers don't record coverage. Preserve them on equal-version retries.
        return (
            self.coverage is not None
            and previous.coverage is not None
            and self.coverage >= previous.coverage
        )


def publish_report(repository, number, run, report):
    endpoint = f"repos/{repository}/pulls/{number}/artifacts"
    name = f"{report.label} image builds"
    publication = Publication(run["id"], run["run_attempt"], report.coverage)
    body = publication.stamp(render(report))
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
            if existing == body or not publication.can_replace(
                Publication.read(existing)
            ):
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
            url=attempt_url(repository, run["id"], run["run_attempt"]),
            sha=run["head_sha"],
            conclusion=run["conclusion"],
            rows=rows,
        )
        publish_report(repository, number, run, report)


def main():
    event = json.loads(
        Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")
    )
    report_run(os.environ["GITHUB_REPOSITORY"], event["workflow_run"])


if __name__ == "__main__":
    main()
