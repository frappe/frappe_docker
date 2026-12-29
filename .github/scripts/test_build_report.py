"""Check report decisions separately from the visible HTML."""

import unittest
from html.parser import HTMLParser

from build_report import IMAGES, Baseline, Report, Row, Scale, duration_cell, render
from image_sizes import GrowthPolicy

MIB = 1024**2
POLICY = GrowthPolicy(100 * MIB, 5)
BASELINE = Baseline(
    "https://github.com/frappe/frappe_docker/actions/runs/12/attempts/1",
    {name: 1024 * MIB for name in IMAGES},
    580,
)


def row(arch, change=0, policy=POLICY, baseline=BASELINE):
    sizes = {name: 1024 * MIB for name in IMAGES}
    sizes["erpnext"] += change
    return Row(arch, "success", 602, sizes, baseline, policy)


def report(*rows, conclusion="success"):
    return Report(
        "v16",
        "main",
        "https://github.com/frappe/frappe_docker/actions/runs/19/attempts/2",
        "f1234567890",
        conclusion,
        rows,
    )


class SummaryTests(unittest.TestCase):
    def test_only_complete_coverage_can_pass(self):
        amd = row("amd64")
        arm = row("arm64", 100 * MIB)
        missing = Row("arm64", "failure", None, {})
        self.assertEqual(report(amd, arm).summary, ("minus", "6 of 6 within limit"))
        for incomplete in (
            missing,
            row("arm64", baseline=None),
            row("arm64", policy=None),
        ):
            with self.subTest(row=incomplete):
                self.assertEqual(
                    report(amd, incomplete).summary, ("partial", "3 of 6 checked")
                )
        self.assertEqual(report(missing).summary, ("flat", "No comparison available"))
        self.assertEqual(
            report(row("amd64", policy=None)).summary, ("flat", "Policy unavailable")
        )

    def test_violation_takes_precedence_over_incomplete_coverage(self):
        data = report(row("amd64", 100 * MIB + 1), row("arm64", policy=None))
        self.assertEqual(data.summary, ("over", "1 of 3 over limit"))

    def test_scale_includes_zero_limits_and_extreme_changes(self):
        for data in (
            report(row("amd64", -600 * MIB), row("arm64", 700 * MIB)),
            report(row("amd64", 0, policy=GrowthPolicy(0, 0))),
            report(row("amd64", 0, policy=None)),
        ):
            scale = Scale.for_report(data)
            for value in [0, *data.limits, *(c.delta for c in data.comparisons)]:
                self.assertGreaterEqual(scale.position(value), 0)
                self.assertLessEqual(scale.position(value), 100)


class VisibleText(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.parts = []
        self.links = []
        self.tags = set()
        self.visible = False
        self.feed(html)
        self.text = " ".join(self.parts)

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        if tag == "body":
            self.visible = True
        if tag == "a":
            self.links.append(dict(attrs)["href"])

    def handle_data(self, data):
        if self.visible and data.strip():
            self.parts.append(data.strip())


class RenderingTests(unittest.TestCase):
    def test_visible_results_and_links(self):
        data = report(
            row("amd64", -18 * MIB), row("arm64", 128 * MIB), conclusion="failure"
        )
        page = VisibleText(render(data))
        self.assertFalse({"script", "details"} & page.tags)
        self.assertIn(data.url, page.links)
        self.assertEqual(page.links.count(BASELINE.url), 2)
        for text in (
            "v16 image builds",
            "amd64",
            "arm64",
            "✓ Passed",
            "✕ Failed",
            "f123456",
            "10m 02s",
            "9m 40s",
            "+0m 22s (+3.8%)",
            "−18",
            "1 of 6 over limit",
            "v16 / arm64 · ERPNext",
            "1,024 → 1,152 MiB (+12.5%)",
            "28 MiB over",
        ):
            self.assertIn(text, page.text)

    def test_missing_policy_shows_changes_without_verdict(self):
        data = report(row("amd64", 128 * MIB, policy=None))
        self.assertFalse(data.limits)
        page = VisibleText(render(data))
        self.assertIn("Policy unavailable", page.text)
        self.assertIn("+128", page.text)
        self.assertIn("+12.5%", page.text)
        self.assertIn("9m 40s", page.text)
        self.assertIn(BASELINE.url, page.links)
        self.assertNotIn("within limit", page.text)
        self.assertNotIn("over limit", page.text)

    def test_missing_baseline_shows_current_values(self):
        page = VisibleText(
            render(report(row("amd64", baseline=None), conclusion="cancelled"))
        )
        self.assertIn("No comparison available", page.text)
        self.assertIn("1,024", page.text)
        self.assertIn("10m 02s", page.text)
        self.assertIn("cancelled", page.text)
        self.assertNotIn("within limit", page.text)

    def test_tiny_changes_remain_visible(self):
        page = VisibleText(render(report(row("amd64", 1), row("arm64", -1))))
        self.assertIn("+<0.1", page.text)
        self.assertIn("−<0.1", page.text)

    def test_duration_change_handles_unchanged_and_zero_time_baselines(self):
        self.assertIn("0m 00s (+0.0%)", duration_cell(10, 10))
        self.assertIn("+0m 10s", duration_cell(10, 0))
        self.assertNotIn("%", duration_cell(10, 0))
        self.assertEqual(duration_cell(None, 10), "—")


if __name__ == "__main__":
    unittest.main()
