import subprocess
import unittest
from dataclasses import replace
from unittest.mock import patch

import report_pr_build as reporter
from test_build_report import report as make_report
from test_build_report import row as make_row

MIB = 1024**2
REPOSITORY = "frappe/frappe_docker"
RUN = {
    "event": "pull_request",
    "id": 19,
    "run_attempt": 2,
    "conclusion": "failure",
    "head_sha": "f1234567890abcdef",
    "path": ".github/workflows/core-build-stable.yml",
}


def job(arch, attempt, conclusion="success", *, version="15"):
    return {
        "name": f"v{version}_test / Build ({arch})",
        "run_attempt": attempt,
        "conclusion": conclusion,
        "steps": [
            {
                "name": "Build",
                "conclusion": "success",
                "started_at": f"2026-11-18T12:00:0{attempt}Z",
                "completed_at": "2026-11-18T12:02:01Z",
            }
        ],
    }


def artifact(arch, attempt, artifact_id, *, version="15"):
    return {
        "name": f"image-sizes-pr-erpnext-{version}-{arch}-attempt-{attempt}",
        "id": artifact_id,
        "expired": False,
        "size_in_bytes": 2000,
    }


class BuildReportTests(unittest.TestCase):
    def test_fork_pull_request_requires_matching_head(self):
        run = {
            **RUN,
            "head_repository": {"id": 34, "owner": {"login": "fork-owner"}},
            "head_branch": "topic/build",
            "head_sha": "current",
            "pull_requests": [],
        }
        head = {"repo": {"id": 34}, "ref": "topic/build", "sha": "current"}
        base = {"ref": "version-15"}
        with patch.object(
            reporter,
            "api",
            return_value=[
                {"number": 41, "head": {**head, "sha": "earlier"}, "base": base},
                {"number": 42, "head": head, "base": base},
            ],
        ) as api:
            self.assertEqual(
                reporter.matching_pull_request(REPOSITORY, run), (42, "version-15")
            )
            self.assertIn("head=fork-owner%3Atopic%2Fbuild", api.call_args.args[0])
            self.assertIsNone(
                reporter.matching_pull_request(REPOSITORY, {**run, "head_sha": "stale"})
            )

    def test_run_association_selects_the_right_pr_with_a_shared_head(self):
        run = {
            **RUN,
            "head_repository": {"id": 34, "owner": {"login": "contributor"}},
            "head_branch": "fix",
        }
        head = {"repo": {"id": 34}, "ref": "fix", "sha": RUN["head_sha"]}
        v15 = {"number": 42, "head": head, "base": {"ref": "version-15"}}
        main = {"number": 43, "head": head, "base": {"ref": "main"}}
        with patch.object(reporter, "api", return_value=[v15, main]):
            self.assertIsNone(reporter.matching_pull_request(REPOSITORY, run))
            self.assertEqual(
                reporter.matching_pull_request(
                    REPOSITORY, {**run, "pull_requests": [v15]}
                ),
                (42, "version-15"),
            )
        with patch.object(reporter, "api", return_value=[main]):
            self.assertIsNone(
                reporter.matching_pull_request(
                    REPOSITORY, {**run, "pull_requests": [v15]}
                )
            )

    def test_report_rows_follow_the_target_branch(self):
        jobs = [{"jobs": [job("amd64", 2, version="16")]}]
        with patch.object(reporter, "api", side_effect=[jobs, []]):
            rows = list(reporter.report_rows(REPOSITORY, RUN, "main"))
        self.assertEqual([row.arch for row in rows], ["amd64", "arm64"])
        with patch.object(reporter, "api", return_value=jobs) as api:
            self.assertEqual(
                list(reporter.report_rows(REPOSITORY, RUN, "version-15")), []
            )
        api.assert_called_once()

    def test_nested_v16_job_uses_baseline_from_before_or_after_workflow_split(self):
        for prefix in ("", "v16 / "):
            with self.subTest(prefix=prefix):
                row = self.baseline_row(prefix=prefix)
                self.assertEqual((row.arch, row.conclusion), ("amd64", "success"))
                self.assertEqual(
                    row.baseline.url,
                    f"https://github.com/{REPOSITORY}/actions/runs/12/attempts/1",
                )
                self.assertEqual(row.duration, 119)
                self.assertEqual(row.baseline.duration, 120)
                self.assertEqual(len(row.comparisons), 3)
                for comparison in row.comparisons.values():
                    self.assertEqual(comparison.delta, 80 * MIB)
                    self.assertEqual(comparison.percent, 8)
                    self.assertIsNone(comparison.excess)

    def test_full_rerun_does_not_reuse_jobs_before_latest_resolution(self):
        prefix = "v16 / v16_test"
        previous = [
            {**job(arch, 1, version="16"), "name": f"{prefix} / Build ({arch})"}
            for arch in ("amd64", "arm64")
        ]
        failed = {
            "name": f"{prefix} / Resolve Versions",
            "run_attempt": 2,
            "conclusion": "failure",
        }
        skipped = {
            "name": f"{prefix} / Build",
            "run_attempt": 2,
            "conclusion": "skipped",
        }
        for pages in (
            [{"jobs": previous}, {"jobs": [failed, skipped]}],
            [{"jobs": [failed]}, {"jobs": previous}],
        ):
            with (
                self.subTest(pages=pages),
                patch.object(reporter, "api", side_effect=[pages, []]) as api,
            ):
                rows = list(reporter.report_rows(REPOSITORY, RUN, "main"))
                self.assertEqual(len(rows), 2)
                self.assertTrue(all(row.conclusion != "success" for row in rows))
                self.assertTrue(
                    all(row.duration is None and not row.sizes for row in rows)
                )
                self.assertEqual(
                    make_report(*rows).summary, ("flat", "No comparison available")
                )
                api.assert_called_once()

    def test_report_pairs_sizes_with_the_selected_job_attempt(self):
        report = {
            "repo": "erpnext",
            "release_line": "15",
            "arch": "arm64",
            "source": {"run_id": 19},
            "images": {
                name: {"compressed_bytes": 1024 * 1024, "history": ["@someone"]}
                for name in ("base", "build", "erpnext")
            },
        }
        with (
            patch.object(
                reporter,
                "api",
                side_effect=[
                    [
                        {
                            "jobs": [
                                {
                                    "name": "v15_test / Resolve Versions",
                                    "run_attempt": 1,
                                },
                                # A later full rerun must not affect this partial rerun.
                                {
                                    "name": "v15_test / Resolve Versions",
                                    "run_attempt": 3,
                                },
                                job("amd64", 3),
                                job("amd64", 2, "failure"),
                                job("arm64", 1),
                            ]
                        }
                    ],
                    [
                        {
                            "artifacts": [
                                artifact("arm64", 1, 72),
                                artifact("arm64", 2, 73),
                                artifact("amd64", 1, 74),
                            ]
                        }
                    ],
                ],
            ),
            patch.object(reporter, "download_report", return_value=report) as download,
        ):
            rows = list(reporter.report_rows(REPOSITORY, RUN, "version-15"))
        download.assert_called_once_with(REPOSITORY, 72)
        self.assertEqual(rows[0], reporter.Row("amd64", "failure", 119, {}))
        self.assertEqual(
            rows[1],
            reporter.Row(
                "arm64", "success", 120, {name: MIB for name in reporter.IMAGES}
            ),
        )

    def baseline_row(
        self,
        *,
        version="16",
        prefix="",
        attempt=1,
        latest=1,
        fields=None,
        baseline_fields=None,
        branch=None,
        expired=False,
        missing=False,
    ):
        target = "main" if version == "16" else "version-15"
        previous_run = {
            **RUN,
            "id": 12,
            "run_attempt": latest,
            "conclusion": "success",
            "head_branch": branch or target,
            "head_repository": {"full_name": REPOSITORY},
            "event": "push",
        }
        current_job = job("amd64", 2, version=version)
        if version == "16":
            current_job["name"] = "v16 / " + current_job["name"]
        recorded_attempt = attempt or 1
        previous_job = job("amd64", recorded_attempt, version=version)
        previous_job["name"] = prefix + previous_job["name"]
        current = {
            "repo": "erpnext",
            "release_line": version,
            "arch": "amd64",
            "source": {"run_id": 19, "run_attempt": 2},
            "images": {
                name: {"compressed_bytes": 1080 * MIB} for name in reporter.IMAGES
            },
            # A forged copy would turn +80 MiB into no growth at all.
            "baseline": {
                "run_id": 12,
                "run_attempt": attempt,
                "sizes": {name: 1080 * MIB for name in reporter.IMAGES},
            },
            **(fields or {}),
        }
        trusted = {
            "repo": "erpnext",
            "release_line": version,
            "arch": "amd64",
            "source": {"run_id": 12, "run_attempt": recorded_attempt},
            "images": {
                name: {"compressed_bytes": 1000 * MIB} for name in reporter.IMAGES
            },
            **(baseline_fields or {}),
        }
        base_artifact = {
            "name": f"image-sizes-erpnext-{version}-amd64",
            "id": 101,
            "expired": expired,
            "size_in_bytes": 2000,
        }
        endpoint = f"repos/{REPOSITORY}/actions/runs"
        responses = {
            f"{endpoint}/19/jobs?filter=all&per_page=100": [{"jobs": [current_job]}],
            f"{endpoint}/19/artifacts?per_page=100": [
                {"artifacts": [artifact("amd64", 2, 73, version=version)]}
            ],
            f"{endpoint}/12": previous_run,
            f"{endpoint}/12/attempts/{recorded_attempt}/jobs?per_page=100": [
                {"jobs": [previous_job]}
            ],
            f"{endpoint}/12/artifacts?per_page=100": [
                {"artifacts": [] if missing else [base_artifact]}
            ],
        }

        def download(repository, artifact_id):
            self.assertEqual(repository, REPOSITORY)
            return {73: current, 101: trusted}[artifact_id]

        with (
            patch.object(reporter, "api", side_effect=lambda url, **kw: responses[url]),
            patch.object(reporter, "download_report", side_effect=download),
        ):
            return next(reporter.report_rows(REPOSITORY, RUN, target))

    def test_report_compares_the_recorded_baseline_attempt(self):
        for attempt, latest, expected_attempt, duration in (
            (1, 2, 1, 120),
            (2, 3, 2, 119),
            (None, 1, 1, 120),
        ):
            with self.subTest(attempt=attempt, latest=latest):
                row = self.baseline_row(version="15", attempt=attempt, latest=latest)
                self.assertEqual(
                    row.baseline.url,
                    f"https://github.com/{REPOSITORY}/actions/runs/12/attempts/{expected_attempt}",
                )
                self.assertEqual(row.baseline.duration, duration)
                self.assertEqual(row.comparisons["base"].baseline, 1000 * MIB)
        for kwargs in (
            {"attempt": None, "latest": 2},
            {"attempt": 999},
            {"attempt": True},
            {"branch": "main"},
        ):
            with self.subTest(kwargs=kwargs):
                row = self.baseline_row(version="15", **kwargs)
                self.assertIsNone(row.baseline)
                self.assertEqual(row.duration, 119)
                self.assertEqual(row.sizes["base"], 1080 * MIB)
                self.assertFalse(row.comparisons)

    def test_unverified_sizes_leave_trusted_timing_intact(self):
        for kwargs in (
            {"expired": True},
            {"missing": True},
            {"baseline_fields": {"arch": "arm64"}},
            {"baseline_fields": {"release_line": "15"}},
            {"baseline_fields": {"source": {"run_id": 13, "run_attempt": 1}}},
            {
                "baseline_fields": {"source": {"run_id": 12, "run_attempt": 2}},
                "latest": 2,
            },
            {"baseline_fields": {"source": {"run_id": 12}}, "latest": 2},
        ):
            with self.subTest(kwargs=kwargs):
                row = self.baseline_row(**kwargs)
                self.assertEqual(
                    row.baseline.url,
                    f"https://github.com/{REPOSITORY}/actions/runs/12/attempts/1",
                )
                self.assertEqual(row.baseline.duration, 120)
                self.assertFalse(row.comparisons)
                self.assertEqual(row.sizes["base"], 1080 * MIB)
                self.assertNotIn("within limit", make_report(row).summary[1])

    def test_failed_download_prevents_artifact_update(self):
        with (
            patch.object(
                reporter, "matching_pull_request", return_value=(42, "version-15")
            ),
            patch.object(
                reporter,
                "api",
                side_effect=[
                    [{"jobs": [job("amd64", 2)]}],
                    [{"artifacts": [artifact("amd64", 2, 73)]}],
                ],
            ),
            patch.object(
                reporter,
                "download_report",
                side_effect=subprocess.CalledProcessError(1, ["gh", "api"]),
            ),
            patch.object(reporter, "publish_report") as update,
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                reporter.report_run(REPOSITORY, RUN)
        update.assert_not_called()

    def test_unrelated_workflow_or_event_does_not_publish(self):
        with patch.object(reporter, "api") as api:
            reporter.report_run(REPOSITORY, {**RUN, "event": "push"})
            reporter.report_run(
                REPOSITORY, {**RUN, "path": ".github/workflows/unknown.yml"}
            )
        api.assert_not_called()

    def test_only_the_target_release_is_published(self):
        for branch, path, prefix, label in (
            ("main", RUN["path"], "v16 / v16_test", "v16"),
            ("version-15", RUN["path"], "v15_test", "v15"),
            ("main", ".github/workflows/core-build-develop.yml", "test", "Develop"),
        ):
            jobs = []
            for arch in ("amd64", "arm64"):
                current = job(arch, 2)
                current["name"] = f"{prefix} / Build ({arch})"
                jobs.append(current)
            with (
                self.subTest(label=label),
                patch.object(
                    reporter, "matching_pull_request", return_value=(42, branch)
                ),
                patch.object(
                    reporter, "api", side_effect=[[{"jobs": jobs}], [], [], {}]
                ) as api,
            ):
                reporter.report_run(REPOSITORY, {**RUN, "path": path})
                writes = [
                    c for c in api.call_args_list if c.kwargs.get("method") == "PUT"
                ]
                self.assertEqual(len(writes), 1)
                self.assertEqual(
                    writes[0].args[0],
                    f"repos/{REPOSITORY}/pulls/42/artifacts/{label}%20image%20builds",
                )
                body = writes[0].kwargs["body"]["body"]
                self.assertIn(f"{label} image builds", body)
                self.assertIn(f"change from {branch}", body)
                self.assertEqual(body.count("1m 59s"), 2)

    def test_policy_is_independent_of_baseline_measurements(self):
        strict = {"max_growth_bytes": 50 * MIB, "max_growth_percent": 5}
        for fields, excess in (
            ({}, None),
            ({"policy": None}, None),
            ({"policy": {"bad": True}}, None),
            ({"policy": {**strict, "max_growth_percent": 2**64}}, None),
            ({"policy": strict}, 30 * MIB),
        ):
            with self.subTest(fields=fields):
                row = self.baseline_row(version="15", fields=fields)
                self.assertEqual(row.baseline.duration, 120)
                self.assertEqual(row.comparisons["base"].delta, 80 * MIB)
                self.assertEqual(row.comparisons["base"].excess, excess)

    def test_missing_image_preserves_other_comparisons_and_warns(self):
        data = {
            "repo": "erpnext",
            "release_line": "16",
            "arch": "amd64",
            "source": {"run_id": 19, "run_attempt": 2},
            "images": {
                "base": {"compressed_bytes": MIB},
                "build": {"compressed_bytes": "bad"},
            },
            "policy": {"max_growth_bytes": MIB, "max_growth_percent": 5},
        }
        with patch.object(reporter, "download_report", return_value=data):
            snapshot = reporter.image_report(
                REPOSITORY, artifact("amd64", 2, 73, version="16"), 19, "16", "amd64", 2
            )
        self.assertEqual(snapshot.sizes, {"base": MIB})
        baseline = reporter.Baseline("url", {"base": MIB}, 100)
        row = reporter.Row(
            "amd64", "success", 100, snapshot.sizes, baseline, snapshot.policy
        )
        report = reporter.Report(
            "v16", "main", "url", RUN["head_sha"], "success", (row,)
        )
        self.assertEqual(report.summary, ("partial", "1 of 3 checked"))

    def test_artifact_data_must_be_numeric_and_match_the_attempt(self):
        data = {
            "repo": "erpnext",
            "release_line": "16",
            "arch": "amd64",
            "source": {"run_id": 19, "run_attempt": 1},
            "images": {name: {"compressed_bytes": MIB} for name in reporter.IMAGES},
        }
        with patch.object(reporter, "download_report", return_value=data):
            self.assertIsNone(
                reporter.image_report(
                    REPOSITORY,
                    artifact("amd64", 2, 73, version="16"),
                    19,
                    "16",
                    "amd64",
                    2,
                )
            )
        for invalid in ("</style><script>", True, -1, 2**64, float("nan")):
            with self.subTest(value=invalid):
                self.assertEqual(
                    reporter.size_values({name: invalid for name in reporter.IMAGES}),
                    {},
                )


class PublishingTests(unittest.TestCase):
    def artifact(self, body):
        return {
            "name": "v16 image builds",
            "creator": {"login": "github-actions[bot]"},
            "commit_oid": RUN["head_sha"],
            "body": body,
        }

    def publish(self, artifacts, report=None, run=RUN):
        if report is None:
            report = make_report(make_row("amd64"), make_row("arm64"))
        with patch.object(reporter, "api", return_value=[[], artifacts]) as api:
            reporter.publish_report(REPOSITORY, 42, run, report)
        return [c for c in api.call_args_list if c.kwargs.get("method") == "PUT"]

    def test_create_and_update_are_bound_to_commit_and_run(self):
        previous = self.artifact(
            reporter.Publication(19, 1, frozenset()).stamp("earlier")
        )
        for artifacts in ([], [previous]):
            with self.subTest(updating=bool(artifacts)):
                [write] = self.publish(artifacts)
                self.assertEqual(
                    write.args[0],
                    f"repos/{REPOSITORY}/pulls/42/artifacts/v16%20image%20builds",
                )
                payload = write.kwargs["body"]
                self.assertEqual(payload["type"], "embedded_html")
                self.assertEqual(payload["commit_oid"], RUN["head_sha"])
                marker = reporter.Publication.read(payload["body"])
                self.assertEqual((marker.run_id, marker.attempt), (19, 2))
                self.assertTrue(marker.coverage)

    def test_stale_guard_is_independent_of_html(self):
        for run_id, attempt in ((20, 1), (19, 3)):
            version = reporter.Publication(run_id, attempt, frozenset())
            for html in (
                "no links",
                """<a href="/actions/runs/1/attempts/1">Baseline</a>
                              <a href='/actions/runs/19/attempts/3'>Build</a>""",
            ):
                with self.subTest(version=version, html=html):
                    self.assertFalse(self.publish([self.artifact(version.stamp(html))]))

    def test_missing_or_malformed_metadata_never_overwrites_a_report(self):
        for malformed in ("", "no marker", "<!-- image-build-report:19:oops -->"):
            with (
                self.subTest(body=malformed),
                patch.object(
                    reporter, "api", return_value=[[self.artifact(malformed)]]
                ) as api,
            ):
                with self.assertRaisesRegex(ValueError, "version"):
                    reporter.publish_report(REPOSITORY, 42, RUN, make_report())
                api.assert_called_once()

    def test_same_attempt_retains_every_available_measurement(self):
        amd, arm = make_row("amd64"), make_row("arm64")
        full = make_report(amd, arm)
        [write] = self.publish([], full)
        existing = self.artifact(write.kwargs["body"]["body"])
        self.assertFalse(self.publish([existing], full))
        for reduced in (
            replace(arm, sizes={}),
            replace(arm, policy=None),
            replace(arm, duration=None),
            replace(arm, baseline=None),
            replace(arm, baseline=replace(arm.baseline, duration=None)),
            replace(arm, sizes={"base": MIB, "build": MIB}),
        ):
            with self.subTest(reduced=reduced):
                partial = make_report(amd, reduced)
                self.assertFalse(self.publish([existing], partial))
                [incomplete] = self.publish([], partial)
                previous = self.artifact(incomplete.kwargs["body"]["body"])
                self.assertEqual(len(self.publish([previous], full)), 1)

    def test_equal_counts_cannot_swap_coverage_and_new_attempt_can_reset_it(self):
        amd, arm = make_row("amd64"), make_row("arm64")
        [first] = self.publish([], make_report(amd, replace(arm, sizes={})))
        earlier = self.artifact(first.kwargs["body"]["body"])
        swapped = make_report(replace(amd, sizes={}), arm)
        self.assertFalse(self.publish([earlier], swapped))
        self.assertEqual(
            len(self.publish([earlier], swapped, {**RUN, "run_attempt": 3})), 1
        )

    def test_previous_marker_without_coverage_is_preserved_until_a_new_attempt(self):
        legacy = self.artifact("<!-- image-build-report:19:2 -->")
        self.assertFalse(self.publish([legacy]))
        self.assertEqual(len(self.publish([legacy], run={**RUN, "run_attempt": 3})), 1)

    def test_unrelated_artifacts_cannot_suppress_report(self):
        newer = self.artifact(reporter.Publication(20, 1, frozenset()).stamp("newer"))
        artifacts = [
            {**newer, "creator": {"login": "someone"}},
            {**newer, "name": "Develop image builds"},
            {**newer, "commit_oid": None},
        ]
        self.assertEqual(len(self.publish(artifacts)), 1)


if __name__ == "__main__":
    unittest.main()
