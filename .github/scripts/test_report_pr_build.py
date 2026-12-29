import subprocess
import unittest
from unittest.mock import patch

import report_pr_build as reporter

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
        current = job("amd64", 2, version="16")
        current["name"] = f"v16 / {current['name']}"
        previous = job("amd64", 1, version="16")
        previous_run = {
            **RUN,
            "id": 12,
            "conclusion": "success",
            "head_branch": "main",
            "head_repository": {"full_name": REPOSITORY},
            "event": "push",
        }
        mib = 1024 * 1024
        report = {
            "repo": "erpnext",
            "release_line": "16",
            "arch": "amd64",
            "source": {"run_id": RUN["id"]},
            "images": {
                image: {"compressed_bytes": 110 * mib} for image in reporter.IMAGES
            },
            "baseline": {
                "run_id": 12,
                "run_attempt": 1,
                "sizes": {image: 100 * mib for image in reporter.IMAGES},
            },
        }
        for prefix in ("", "v16 / "):
            with (
                self.subTest(prefix=prefix),
                patch.object(
                    reporter,
                    "api",
                    side_effect=[
                        [{"jobs": [current]}],
                        [{"artifacts": [artifact("amd64", 2, 73, version="16")]}],
                        previous_run,
                        [{"jobs": [{**previous, "name": prefix + previous["name"]}]}],
                    ],
                ),
                patch.object(reporter, "download_report", return_value=report),
            ):
                row = next(reporter.report_rows(REPOSITORY, RUN, "main"))
                self.assertEqual((row.arch, row.conclusion), ("amd64", "success"))
                self.assertEqual(
                    row.baseline.url, f"https://github.com/{REPOSITORY}/actions/runs/12"
                )
                self.assertEqual(row.duration, 119)
                self.assertEqual(row.baseline.duration, 120)
                self.assertEqual(len(row.comparisons), 3)
                for comparison in row.comparisons.values():
                    self.assertEqual(comparison.delta, 10 * MIB)
                    self.assertEqual(comparison.percent, 10)
                    self.assertIsNone(comparison.excess)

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

    def test_report_compares_the_recorded_baseline_attempt(self):
        previous_run = {
            **RUN,
            "id": 12,
            "conclusion": "success",
            "head_branch": "version-15",
            "head_repository": {"full_name": REPOSITORY},
            "event": "push",
        }
        mib = 1024 * 1024
        report = {
            "repo": "erpnext",
            "release_line": "15",
            "arch": "amd64",
            "source": {"run_id": RUN["id"]},
            "images": {
                image: {"compressed_bytes": 110 * mib} for image in reporter.IMAGES
            },
            "baseline": {
                "run_id": 12,
                "run_attempt": 1,
                "sizes": {image: 100 * mib for image in reporter.IMAGES},
            },
        }
        for attempt, previous_latest, expected_time in (
            (1, 2, 120),
            (None, 1, 120),
            (None, 2, None),
        ):
            with self.subTest(attempt=attempt, previous_latest=previous_latest):
                report["baseline"]["run_attempt"] = attempt
                responses = [
                    [{"jobs": [job("amd64", 2)]}],
                    [{"artifacts": [artifact("amd64", 2, 73)]}],
                    {**previous_run, "run_attempt": previous_latest},
                    [{"jobs": [job("amd64", 1)]}],
                ]
                with (
                    patch.object(reporter, "api", side_effect=responses) as api,
                    patch.object(reporter, "download_report", return_value=report),
                ):
                    row = next(reporter.report_rows(REPOSITORY, RUN, "version-15"))
                self.assertEqual(
                    row.baseline.url, f"https://github.com/{REPOSITORY}/actions/runs/12"
                )
                self.assertEqual(row.duration, 119)
                self.assertEqual(row.baseline.duration, expected_time)
                for comparison in row.comparisons.values():
                    self.assertEqual(comparison.baseline, 100 * mib)
                    self.assertEqual(comparison.current, 110 * mib)
                if attempt or previous_latest == 1:
                    self.assertIn("/runs/12/attempts/1/jobs", api.call_args.args[0])
                else:
                    self.assertEqual(api.call_count, 3)

        with (
            patch.object(
                reporter,
                "api",
                side_effect=[
                    [{"jobs": [job("amd64", 2)]}],
                    [{"artifacts": [artifact("amd64", 2, 73)]}],
                    {**previous_run, "head_branch": "main"},
                ],
            ),
            patch.object(reporter, "download_report", return_value=report),
        ):
            row = next(reporter.report_rows(REPOSITORY, RUN, "version-15"))
        self.assertIsNone(row.baseline)
        self.assertEqual(row.duration, 119)
        self.assertEqual(row.sizes, {name: 110 * mib for name in reporter.IMAGES})
        self.assertFalse(row.comparisons)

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
        previous = {
            **RUN,
            "id": 12,
            "conclusion": "success",
            "head_branch": "version-15",
            "head_repository": {"full_name": REPOSITORY},
            "event": "push",
        }
        report = {
            "repo": "erpnext",
            "release_line": "15",
            "arch": "amd64",
            "source": {"run_id": 19, "run_attempt": 2},
            "images": {
                name: {"compressed_bytes": 1080 * MIB} for name in reporter.IMAGES
            },
            "baseline": {
                "run_id": 12,
                "run_attempt": 1,
                "sizes": {name: 1000 * MIB for name in reporter.IMAGES},
            },
        }
        strict = {"max_growth_bytes": 50 * MIB, "max_growth_percent": 5}
        for fields, excess in (
            ({}, None),
            ({"policy": None}, None),
            ({"policy": {"bad": True}}, None),
            ({"policy": {**strict, "max_growth_percent": 2**64}}, None),
            ({"policy": strict}, 30 * MIB),
        ):
            with (
                self.subTest(fields=fields),
                patch.object(
                    reporter,
                    "api",
                    side_effect=[
                        [{"jobs": [job("amd64", 2)]}],
                        [{"artifacts": [artifact("amd64", 2, 73)]}],
                        previous,
                        [{"jobs": [job("amd64", 1)]}],
                    ],
                ),
                patch.object(
                    reporter, "download_report", return_value={**report, **fields}
                ),
            ):
                row = next(reporter.report_rows(REPOSITORY, RUN, "version-15"))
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

    def publish(self, artifacts, body="report"):
        with patch.object(reporter, "api", return_value=[[], artifacts]) as api:
            reporter.publish_report(REPOSITORY, 42, RUN, "v16", body)
        return [c for c in api.call_args_list if c.kwargs.get("method") == "PUT"]

    def test_create_and_update_are_bound_to_commit_and_run(self):
        previous = self.artifact(reporter.RunVersion(19, 1).stamp("earlier"))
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
                self.assertEqual(
                    reporter.RunVersion.read(payload["body"]),
                    reporter.RunVersion(19, 2),
                )

    def test_stale_guard_is_independent_of_html(self):
        for version in (reporter.RunVersion(20, 1), reporter.RunVersion(19, 3)):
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
                    reporter.publish_report(REPOSITORY, 42, RUN, "v16", "new")
                api.assert_called_once()

    def test_retry_can_complete_an_incomplete_report_without_duplicate_writes(self):
        earlier = self.artifact(reporter.RunVersion(19, 2).stamp("incomplete"))
        [write] = self.publish([earlier], "complete")
        updated = self.artifact(write.kwargs["body"]["body"])
        self.assertFalse(self.publish([updated], "complete"))

    def test_unrelated_artifacts_cannot_suppress_report(self):
        newer = self.artifact(reporter.RunVersion(20, 1).stamp("newer"))
        artifacts = [
            {**newer, "creator": {"login": "someone"}},
            {**newer, "name": "Develop image builds"},
            {**newer, "commit_oid": None},
        ]
        self.assertEqual(len(self.publish(artifacts)), 1)


if __name__ == "__main__":
    unittest.main()
