"""Publish a completed image build as an HTML pull request artifact."""

from __future__ import annotations

import json
import os
import re
import subprocess
import zipfile
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from html import escape
from pathlib import Path
from urllib.parse import quote, urlencode

from image_sizes import (
    ARCHITECTURES,
    ROOT,
    artifact_name,
    download_report,
    growth_exceeds,
    trusted_run,
    valid_policy,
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
IMAGES = ("base", "build", "erpnext")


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


def build_status(conclusion):
    if conclusion is None:
        return "—"
    return {"success": "✓ Passed", "failure": "✕ Failed"}.get(
        conclusion, escape(conclusion.replace("_", " "))
    )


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


def duration_text(seconds):
    minutes, seconds = divmod(abs(seconds), 60)
    return f"{minutes}m {seconds:02d}s"


@dataclass(frozen=True)
class Size:
    current: int
    baseline: int | None = None
    policy: dict | None = None

    @property
    def limit(self):
        # Both thresholds must be exceeded, so the marker may differ by image.
        return max(
            self.policy["max_growth_bytes"],
            self.baseline * self.policy["max_growth_percent"] / 100,
        )

    @property
    def over(self):
        return self.baseline is not None and growth_exceeds(
            self.current, self.baseline, self.policy
        )

    @property
    def change(self):
        return self.current - self.baseline if self.baseline is not None else None


@dataclass(frozen=True)
class Row:
    version: str
    arch: str
    conclusion: str | None
    baseline_run: int | None
    duration: int | None
    previous_duration: int | None
    sizes: dict[str, Size]


def size_values(values):
    if not isinstance(values, dict):
        return {}
    sizes = {image: values.get(image) for image in IMAGES}
    if any(
        type(value) is not int or not 0 <= value < 2**64 for value in sizes.values()
    ):
        return {}
    return sizes


def image_report(repository, artifact, run_id, version, arch, attempt):
    if not artifact or artifact["expired"] or artifact["size_in_bytes"] > 1024 * 1024:
        return {}, None, None
    try:
        # Only validated numeric measurements and limits enter the HTML.
        report = download_report(repository, artifact["id"])
        if (report["repo"], report["release_line"], report["arch"]) != (
            "erpnext",
            version,
            arch,
        ) or report["source"]["run_id"] != run_id:
            return {}, None, None
        source_attempt = report["source"].get("run_attempt")
        if source_attempt is not None and (
            type(source_attempt) is not int or source_attempt != attempt
        ):
            return {}, None, None
        sizes = size_values(
            {image: report["images"][image]["compressed_bytes"] for image in IMAGES}
        )
        baseline = report.get("baseline")
        if not isinstance(baseline, dict):
            return sizes, None, None
        if "policy" in report:
            policy = report["policy"]
        else:
            # Older reports predate the policy snapshot.
            policy = json.loads((ROOT / ".github/image-size-policy.json").read_text())
        if not valid_policy(policy) or any(value >= 2**64 for value in policy.values()):
            return sizes, None, None
        return sizes, baseline, policy
    except (KeyError, TypeError, ValueError, zipfile.BadZipFile):
        return {}, None, None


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
            return None, None, {}
        previous = baseline_run(run_id)
        if previous is None:
            return None, None, {}

        attempt = baseline.get("run_attempt")
        if attempt is None and previous["run_attempt"] == 1:
            attempt = 1  # Reports from before attempt tracking.
        duration = None
        if type(attempt) is int and 0 < attempt <= previous["run_attempt"]:
            job = baseline_jobs(run_id, attempt).get(job_name, {})
            duration = build_duration(build_step(job))
        return run_id, duration, size_values(baseline.get("sizes"))

    for arch in ARCHITECTURES:
        job_name = f"{job_prefix} / Build ({arch})"
        job = jobs.get(job_name, {})
        step = build_step(job)
        sizes, baseline, policy = {}, None, None
        if step.get("conclusion") == "success":
            name = artifact_name("erpnext", version, arch, attempt=job["run_attempt"])
            sizes, baseline, policy = image_report(
                repository,
                artifacts.get(name),
                run["id"],
                version,
                arch,
                job["run_attempt"],
            )
        baseline_id, previous_time, previous_sizes = baseline_measurements(
            baseline, job_name
        )
        yield Row(
            version,
            arch,
            job.get("conclusion"),
            baseline_id,
            build_duration(step),
            previous_time,
            {
                name: Size(value, previous_sizes.get(name), policy)
                for name, value in sizes.items()
            },
        )


def percentage(change, previous):
    return f"{100 * change / previous:+.1f}%" if previous else "—"


def duration_cell(current, previous):
    if current is None:
        return "—"
    result = f"<b>{duration_text(current)}</b>"
    if previous is None:
        return result
    delta = current - previous
    sign = "+" if delta > 0 else "−" if delta < 0 else ""
    direction = "plus" if delta > 0 else "minus" if delta < 0 else "flat"
    relative = f" ({percentage(delta, previous)})" if previous else ""
    return (
        f"{result}<small>from {duration_text(previous)}</small>"
        f'<span class="{direction}">{sign}{duration_text(delta)}{relative}</span>'
    )


def amount(value):
    """Compact MiB values, keeping sub-tenth changes visible."""
    if 0 < value < 0.1 * 1024**2:
        return "&lt;0.1"
    return f"{value / 1024**2:,.1f}".removesuffix(".0")


def metric(size, span):
    if not size or size.change is None:
        current = amount(size.current) if size else "—"
        return f'<div class="metric flat"><div class="value"><b>{current}</b><span>—</span></div></div>'

    change = size.change
    direction = "minus" if change < 0 else "plus" if change > 0 else "flat"
    sign = "−" if change < 0 else "+" if change > 0 else ""
    split = ""
    if size.over:
        direction = "over"
        sign = "✕ +"
        split = f"--split:{100 * size.limit / change:.4f}%;"
    width = 100 * abs(change) / span
    left = "var(--zero)" if change >= 0 else f"calc(var(--zero) - {width:.4f}%)"
    return (
        f'<div class="metric {direction}"><div class="value">'
        f"<b>{amount(size.current)}</b><span>{sign}{amount(abs(change))}</span></div>"
        f"<small>from {amount(size.baseline)} <span>{percentage(change, size.baseline)}</span></small>"
        f'<div class="track" aria-hidden="true" style="--limit:calc(var(--zero) + {100 * size.limit / span:.4f}%)">'
        f'<i style="left:{left};width:{width:.4f}%;{split}"></i></div></div>'
    )


def report_html(repository, run, label, rows, *, branch="main"):
    run_url = f"https://github.com/{repository}/actions/runs/{run['id']}/attempts/{run['run_attempt']}"
    sizes = [size for row in rows for size in row.sizes.values()]
    compared = [size for size in sizes if size.change is not None]
    total = len(rows) * len(IMAGES)
    failed = sum(size.over for size in compared)
    if failed:
        status = f'<span class="tag over">{failed} of {len(compared)} over limit</span>'
    elif compared:
        status = f'<span class="tag minus">{len(compared)} within limit</span>'
    else:
        status = f'<span class="tag flat">{len(sizes)} of {total} measured</span>'

    # One scale for all targets, including reductions and unusually large increases.
    limit = max((size.limit for size in compared), default=0)
    changes = [size.change for size in compared]
    left = max(limit * 0.3, -min(changes, default=0))
    right = max(limit * 1.4, max(changes, default=0))
    span = (left + right) or 1
    css = Path(__file__).with_suffix(".css").read_text(encoding="utf-8")
    parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{label} image builds</title><style>{css}</style></head>",
        f'<body style="--zero:{100 * left / span:.4f}%">',
        f"<header><h1>{label} image builds</h1>{status}</header>",
        f'<div class="meta"><span>Compressed size and change from {escape(branch)} · MiB</span>',
        f'<span><a href="{escape(run_url)}">Workflow run</a> · <code>{escape(run["head_sha"][:7])}</code> · {build_status(run["conclusion"])}</span></div>',
    ]
    if compared:
        marker = "Growth limit"
        if all(size.limit == limit for size in compared):
            marker = f"+{amount(limit)} MiB limit"
        parts.append(
            '<div class="legend"><span class="minus"><i></i>Smaller</span>'
            '<span class="plus"><i></i>Larger</span><span class="over"><i></i>Over limit</span>'
            '<span><i class="zero"></i>No change</span>'
            f'<span><i class="limit"></i>{marker}</span></div>'
        )
    parts.append(
        '<div class="row head"><div>Target</div><div>Base</div><div>Build</div>'
        "<div>ERPNext</div><div>Bake</div></div>"
    )
    alerts = []
    for row in rows:
        version = "develop" if row.version == "develop" else f"v{row.version}"
        baseline = "—"
        if row.baseline_run is not None:
            url = f"https://github.com/{repository}/actions/runs/{row.baseline_run}"
            baseline = f'<a href="{escape(url)}">Baseline</a>'
        parts.append(
            f'<div class="row"><div class="target"><strong>{row.arch}</strong>'
            f"<span>{build_status(row.conclusion)}</span>{baseline}</div>"
        )
        for name, title in zip(IMAGES, ("Base", "Build", "ERPNext")):
            size = row.sizes.get(name)
            parts.append(metric(size, span))
            if size and size.over:
                percent = (
                    f" (+{100 * size.change / size.baseline:.1f}%)"
                    if size.baseline
                    else ""
                )
                alerts.append(
                    f'<div class="alert"><strong>✕ {version} / {row.arch} · {title}</strong>'
                    f"<span>{amount(size.baseline)} → {amount(size.current)} MiB{percent}</span>"
                    f"<strong>{amount(size.change - size.limit)} MiB over</strong></div>"
                )
        parts.append(
            f'<div class="time"><span class="time-label">Bake </span>{duration_cell(row.duration, row.previous_duration)}</div></div>'
        )
    parts.extend(alerts)
    if compared:
        policy = compared[0].policy
        thresholds = "the absolute and percentage limits"
        if all(size.policy == policy for size in compared):
            thresholds = f'{amount(policy["max_growth_bytes"])} MiB and {policy["max_growth_percent"]:g}%'
        parts.append(
            f"<footer>Growth fails the size check only when it exceeds both {thresholds}.</footer>"
        )
    if len(compared) < total:
        parts.append(
            "<footer>— No measurement or branch baseline available. Only measured comparisons count toward the size check.</footer>"
        )
    parts.append("</body></html>")
    return "\n".join(parts)


def publish_report(repository, number, run, label, body):
    endpoint = f"repos/{repository}/pulls/{number}/artifacts"
    name = f"{label} image builds"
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
            previous = re.search(
                r'/actions/runs/(\d+)/attempts/(\d+)"', artifact["body"]
            )
            if previous and tuple(map(int, previous.groups())) > (
                run["id"],
                run["run_attempt"],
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
    rows = list(report_rows(repository, run, branch))
    if rows:
        body = report_html(repository, run, label, rows, branch=branch)
        publish_report(repository, number, run, label, body)


def main():
    event = json.loads(
        Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")
    )
    report_run(os.environ["GITHUB_REPOSITORY"], event["workflow_run"])


if __name__ == "__main__":
    main()
