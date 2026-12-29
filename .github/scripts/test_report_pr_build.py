import json
import subprocess
import unittest
from unittest.mock import call, patch

import report_pr_build as reporter

MIB = 1024**2
POLICY = {"max_growth_bytes": 100 * MIB, "max_growth_percent": 5}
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
        self.assertEqual(
            [[row.version, row.arch] for row in rows],
            [["16", "amd64"], ["16", "arm64"]],
        )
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
                self.assertEqual(
                    (row.version, row.arch, row.conclusion), ("16", "amd64", "success")
                )
                body = reporter.report_html(REPOSITORY, RUN, "v16", [row])
                self.assertIn(
                    'href="https://github.com/frappe/frappe_docker/actions/runs/12"',
                    body,
                )
                self.assertIn("✓ Passed", body)
                self.assertIn("from 2m 00s", body)
                self.assertIn("1m 59s", body)
                self.assertIn("−0m 01s (-0.8%)", body)
                self.assertEqual(body.count("from 100 "), 3)
                self.assertEqual(body.count("<b>110</b><span>+10</span>"), 3)
                self.assertEqual(body.count("+10.0%"), 3)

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
        self.assertEqual(
            rows,
            [
                reporter.Row("15", "amd64", "failure", None, 119, None, {}),
                reporter.Row(
                    "15",
                    "arm64",
                    "success",
                    None,
                    120,
                    None,
                    {name: reporter.Size(MIB) for name in reporter.IMAGES},
                ),
            ],
        )
        body = reporter.report_html(REPOSITORY, RUN, "v15", rows, branch="version-15")
        self.assertIn(
            'attempts/2">Workflow run</a> · <code>f123456</code> · ✕ Failed', body
        )
        self.assertIn("change from version-15", body)
        self.assertIn("3 of 6 measured", body)
        self.assertNotIn('class="track"', body)
        self.assertNotIn("within limit", body)
        self.assertNotIn("@someone", body)

    def test_status_distinguishes_passed_and_cancelled_runs(self):
        for conclusion, status in (("success", "✓ Passed"), ("cancelled", "cancelled")):
            with self.subTest(conclusion=conclusion):
                body = reporter.report_html(
                    REPOSITORY, {**RUN, "conclusion": conclusion}, "v16", []
                )
                self.assertIn(f" · {status}", body)

    def test_duration_change_handles_unchanged_and_zero_time_baselines(self):
        self.assertIn("0m 00s (+0.0%)", reporter.duration_cell(10, 10))
        self.assertIn("+0m 10s", reporter.duration_cell(10, 0))
        self.assertNotIn("%", reporter.duration_cell(10, 0))
        self.assertEqual(reporter.duration_cell(None, 10), "—")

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
                self.assertEqual(row.baseline_run, 12)
                self.assertEqual(row.duration, 119)
                self.assertEqual(row.previous_duration, expected_time)
                for image in reporter.IMAGES:
                    self.assertEqual(row.sizes[image].baseline, 100 * mib)
                    self.assertEqual(row.sizes[image].current, 110 * mib)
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
        self.assertIsNone(row.baseline_run)
        self.assertIsNone(row.previous_duration)
        self.assertEqual(row.duration, 119)
        for size in row.sizes.values():
            self.assertIsNone(size.change)
            self.assertEqual(size.current, 110 * mib)

    def test_failed_download_prevents_artifact_update(self):
        event = {
            "workflow_run": {
                **RUN,
                "path": ".github/workflows/core-build-stable.yml",
                "event": "pull_request",
            }
        }
        with (
            patch.dict(
                "os.environ",
                {"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_EVENT_PATH": "event.json"},
            ),
            patch.object(reporter.Path, "read_text", return_value=json.dumps(event)),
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
                reporter.main()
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
                self.assertIn(f"<h1>{label} image builds</h1>", body)
                self.assertIn(f"change from {branch}", body)
                self.assertEqual(body.count("1m 59s"), 2)

    def test_html_shows_all_sizes_and_only_flags_excess_growth(self):
        rows = []
        for arch in ("amd64", "arm64"):
            sizes = {
                "base": reporter.Size(300 * MIB, 318 * MIB, POLICY),
                "build": reporter.Size(4200 * MIB, 4000 * MIB, POLICY),
                "erpnext": reporter.Size(
                    (1152 if arch == "arm64" else 1124) * MIB, 1024 * MIB, POLICY
                ),
            }
            rows.append(reporter.Row("16", arch, "success", 12, 602, 580, sizes))
        body = reporter.report_html(REPOSITORY, RUN, "v16", rows)
        self.assertIn("<!doctype html>", body)
        self.assertNotIn("<script", body)
        self.assertNotIn("<details", body)
        self.assertEqual(body.count('class="track"'), 6)
        self.assertEqual(body.count("10m 02s"), 2)
        self.assertIn("1 of 6 over limit", body)
        self.assertIn("v16 / arm64 · ERPNext", body)
        self.assertIn("1,024 → 1,152 MiB (+12.5%)", body)
        self.assertIn("28 MiB over", body)
        self.assertIn("−18", body)
        self.assertIn("--split:78.1250%", body)
        self.assertIn("Growth limit", body)
        self.assertEqual(body.count('class="metric over"'), 1)

    def test_artifact_data_must_be_numeric_and_match_the_attempt(self):
        data = {
            "repo": "erpnext",
            "release_line": "16",
            "arch": "amd64",
            "source": {"run_id": 19, "run_attempt": 2},
            "images": {name: {"compressed_bytes": MIB} for name in reporter.IMAGES},
            "baseline": {
                "run_id": 10,
                "sizes": {name: MIB for name in reporter.IMAGES},
            },
            "policy": {**POLICY, "max_growth_percent": 7},
        }

        def read():
            with patch.object(reporter, "download_report", return_value=data):
                return reporter.image_report(
                    REPOSITORY,
                    artifact("amd64", 2, 73, version="16"),
                    19,
                    "16",
                    "amd64",
                    2,
                )

        self.assertEqual(read()[2]["max_growth_percent"], 7)
        data["source"]["run_attempt"] = 1
        self.assertEqual(read(), ({}, None, None))
        data["source"]["run_attempt"] = 2
        for invalid in ("</style><script>", True, -1, 2**64, float("nan")):
            with self.subTest(value=invalid):
                self.assertEqual(
                    reporter.size_values({name: invalid for name in reporter.IMAGES}),
                    {},
                )
                data["policy"]["max_growth_percent"] = invalid
                self.assertEqual(read()[1:], (None, None))

    def test_publish_creates_or_updates_named_artifact_for_built_commit(self):
        endpoint = f"repos/{REPOSITORY}/pulls/42/artifacts"
        for label in ("v16", "v15", "Develop"):
            body = reporter.report_html(REPOSITORY, RUN, label, [])
            previous = {
                "name": f"{label} image builds",
                "creator": {"login": "github-actions[bot]"},
                "commit_oid": RUN["head_sha"],
                "body": reporter.report_html(
                    REPOSITORY, {**RUN, "run_attempt": 1}, label, []
                ),
            }
            for artifacts in ([], [previous]):
                with (
                    self.subTest(label=label, updating=bool(artifacts)),
                    patch.object(reporter, "api", return_value=[artifacts]) as api,
                ):
                    reporter.publish_report(REPOSITORY, 42, RUN, label, body)
                    self.assertEqual(
                        api.call_args_list,
                        [
                            call(
                                f"{endpoint}?commit_oid={RUN['head_sha']}&per_page=100",
                                paginate=True,
                            ),
                            call(
                                f"{endpoint}/{label}%20image%20builds",
                                method="PUT",
                                body={
                                    "type": "embedded_html",
                                    "body": body,
                                    "commit_oid": RUN["head_sha"],
                                },
                            ),
                        ],
                    )

    def test_delayed_run_does_not_replace_a_newer_run_or_attempt(self):
        for newer in ({**RUN, "id": 20}, {**RUN, "run_attempt": 3}):
            artifact = {
                "name": "v16 image builds",
                "creator": {"login": "github-actions[bot]"},
                "commit_oid": RUN["head_sha"],
                "body": reporter.report_html(REPOSITORY, newer, "v16", []),
            }
            with (
                self.subTest(newer=newer),
                patch.object(reporter, "api", return_value=[[], [artifact]]) as api,
            ):
                reporter.publish_report(REPOSITORY, 42, RUN, "v16", "Report")
                api.assert_called_once()
                self.assertTrue(api.call_args.kwargs["paginate"])

    def test_unrelated_artifacts_cannot_suppress_report(self):
        newer = {
            "name": "v16 image builds",
            "creator": {"login": "github-actions[bot]"},
            "commit_oid": RUN["head_sha"],
            "body": reporter.report_html(REPOSITORY, {**RUN, "id": 20}, "v16", []),
        }
        artifacts = [
            {**newer, "creator": {"login": "someone"}},
            {**newer, "name": "Develop image builds"},
            {**newer, "commit_oid": None},
        ]
        with patch.object(reporter, "api", return_value=[artifacts]) as api:
            reporter.publish_report(REPOSITORY, 42, RUN, "v16", "Report")
            self.assertEqual(api.call_args.kwargs["method"], "PUT")


if __name__ == "__main__":
    unittest.main()
