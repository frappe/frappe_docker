"""Model and render a self-contained HTML image build report."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from html import escape
from pathlib import Path

from image_sizes import GrowthPolicy, ImageComparison, compare_size

IMAGES = {"base": "Base", "build": "Build", "erpnext": "ERPNext"}


@dataclass(frozen=True)
class Baseline:
    url: str
    sizes: dict[str, int]
    duration: int | None


@dataclass(frozen=True)
class Row:
    arch: str
    conclusion: str | None
    duration: int | None
    sizes: dict[str, int]
    baseline: Baseline | None = None
    policy: GrowthPolicy | None = None

    @cached_property
    def comparisons(self) -> dict[str, ImageComparison]:
        if not self.baseline:
            return {}
        return {
            name: compare_size(current, self.baseline.sizes[name], self.policy)
            for name, current in self.sizes.items()
            if name in self.baseline.sizes
        }


@dataclass(frozen=True)
class Report:
    label: str
    branch: str
    url: str
    sha: str
    conclusion: str
    rows: tuple[Row, ...]

    @property
    def total(self):
        return len(self.rows) * len(IMAGES)

    @cached_property
    def comparisons(self):
        return [c for row in self.rows for c in row.comparisons.values()]

    @cached_property
    def limits(self):
        return {c.limit for c in self.comparisons if c.limit is not None}

    @property
    def coverage(self) -> frozenset[str]:
        """Identify individual results so retries cannot trade one result for another."""
        fields = set()
        for row in self.rows:
            arch = row.arch
            if row.conclusion is not None:
                fields.add(f"{arch}.status")
            if row.duration is not None:
                fields.add(f"{arch}.time")
            if row.baseline:
                fields.add(f"{arch}.baseline")
                if row.baseline.duration is not None:
                    fields.add(f"{arch}.baseline.time")
            fields.update(f"{arch}.{name}.size" for name in row.sizes)
            for name, comparison in row.comparisons.items():
                fields.add(f"{arch}.{name}.change")
                if comparison.limit is not None:
                    fields.add(f"{arch}.{name}.verdict")
        return frozenset(fields)

    @property
    def summary(self):
        checked = sum(c.limit is not None for c in self.comparisons)
        failed = sum(bool(c.excess) for c in self.comparisons)
        if failed:
            return "over", f"{failed} of {checked} over limit"
        if not self.comparisons:
            return "flat", "No comparison available"
        if not checked:
            return "flat", "Policy unavailable"
        if checked < self.total:
            return "partial", f"{checked} of {self.total} checked"
        return "minus", f"{checked} of {self.total} within limit"


@dataclass(frozen=True)
class Scale:
    start: float
    span: float

    @classmethod
    def for_report(cls, report: Report):
        # Share a zero point across all targets and leave space around the limit.
        limit = max(report.limits, default=0)
        changes = [c.delta for c in report.comparisons]
        low = min([-0.3 * limit, *changes])
        high = max([1.4 * limit, *changes])
        return cls(low, high - low or 1)

    def position(self, value):
        return 100 * (value - self.start) / self.span


def build_status(conclusion):
    if conclusion is None:
        return "—"
    return {"success": "✓ Passed", "failure": "✕ Failed"}.get(
        conclusion, escape(conclusion.replace("_", " "))
    )


def duration_text(seconds):
    minutes, seconds = divmod(abs(seconds), 60)
    return f"{minutes}m {seconds:02d}s"


def direction(delta):
    if delta > 0:
        return "plus", "+"
    if delta < 0:
        return "minus", "−"
    return "flat", ""


def duration_cell(current, previous):
    if current is None:
        return "—"
    result = f"<b>{duration_text(current)}</b>"
    if previous is None:
        return result
    delta = current - previous
    color, sign = direction(delta)
    relative = f" ({100 * delta / previous:+.1f}%)" if previous else ""
    return (
        f"{result}<small>from {duration_text(previous)}</small>"
        f'<span class="{color}">{sign}{duration_text(delta)}{relative}</span>'
    )


def amount(value):
    """Compact MiB values, keeping sub-tenth changes visible."""
    if 0 < value < 0.1 * 1024**2:
        return "&lt;0.1"
    return f"{value / 1024**2:,.1f}".removesuffix(".0")


def bar(change: ImageComparison, scale: Scale):
    left = scale.position(min(0, change.delta))
    width = 100 * abs(change.delta) / scale.span
    style = ""
    if change.limit is not None:
        style = f"--marker:block;--limit:{scale.position(change.limit):.4f}%;"
        if change.excess:
            style += f"--split:{100 * change.limit / change.delta:.4f}%;"
    return (
        f'<div class="track" aria-hidden="true" style="{style}">'
        f'<i style="left:{left:.4f}%;width:{width:.4f}%"></i></div>'
    )


def metric(current, change: ImageComparison | None, scale: Scale):
    if change is None:
        value = amount(current) if current is not None else "—"
        return f'<div class="metric flat"><div class="value"><b>{value}</b><span>—</span></div></div>'

    color, sign = direction(change.delta)
    if change.excess:
        color, sign = "over", "✕ +"
    relative = f"{change.percent:+.1f}%" if change.percent is not None else "—"
    return (
        f'<div class="metric {color}"><div class="value">'
        f"<b>{amount(current)}</b><span>{sign}{amount(abs(change.delta))}</span></div>"
        f"<small>from {amount(change.baseline)} <span>{relative}</span></small>"
        f"{bar(change, scale)}</div>"
    )


def header(report):
    color, status = report.summary
    return (
        f'<header><h1>{escape(report.label)} image builds</h1><span class="tag {color}">{status}</span></header>'
        f'<div class="meta"><span>Compressed size and change from {escape(report.branch)} · MiB</span>'
        f'<span><a href="{escape(report.url)}">Workflow run</a> · <code>{escape(report.sha[:7])}</code>'
        f" · {build_status(report.conclusion)}</span></div>"
    )


def legend(report):
    if not report.comparisons:
        return ""
    items = [
        '<span class="minus"><i></i>Smaller</span>',
        '<span class="plus"><i></i>Larger</span>',
        '<span><i class="zero"></i>No change</span>',
    ]
    if report.limits:
        marker = "Growth limit"
        if len(report.limits) == 1:
            marker = f"+{amount(next(iter(report.limits)))} MiB limit"
        items.extend(
            [
                '<span class="over"><i></i>Over limit</span>',
                f'<span><i class="limit"></i>{marker}</span>',
            ]
        )
    return '<div class="legend">' + "".join(items) + "</div>"


def render_row(row, scale):
    baseline = "—"
    previous_time = None
    if row.baseline:
        baseline = f'<a href="{escape(row.baseline.url)}">Baseline</a>'
        previous_time = row.baseline.duration
    cells = "".join(
        metric(row.sizes.get(name), row.comparisons.get(name), scale) for name in IMAGES
    )
    return (
        f'<div class="row"><div class="target"><strong>{escape(row.arch)}</strong>'
        f"<span>{build_status(row.conclusion)}</span>{baseline}</div>{cells}"
        f'<div class="time"><span class="time-label">Bake </span>{duration_cell(row.duration, previous_time)}</div></div>'
    )


def violations(report):
    for row in report.rows:
        for name, change in row.comparisons.items():
            if change.excess:
                relative = (
                    f" ({change.percent:+.1f}%)" if change.percent is not None else ""
                )
                yield (
                    f'<div class="alert"><strong>✕ {escape(report.label)} / {escape(row.arch)} · {IMAGES[name]}</strong>'
                    f"<span>{amount(change.baseline)} → {amount(change.current)} MiB{relative}</span>"
                    f"<strong>{amount(change.excess)} MiB over</strong></div>"
                )


def notes(report):
    policies = {row.policy for row in report.rows if row.comparisons and row.policy}
    if policies:
        thresholds = "the absolute and percentage limits"
        if len(policies) == 1:
            policy = policies.pop()
            thresholds = f"{amount(policy.max_growth_bytes)} MiB and {policy.max_growth_percent:g}%"
        yield f"<footer>Growth fails the size check only when it exceeds both {thresholds}.</footer>"
    if any(c.limit is None for c in report.comparisons):
        yield "<footer>No valid policy was recorded for some measurements. Their changes have no limit marker or verdict.</footer>"
    if len(report.comparisons) < report.total:
        yield "<footer>— A measurement or baseline was unavailable.</footer>"


def render(report: Report) -> str:
    scale = Scale.for_report(report)
    css = Path(__file__).with_name("report_pr_build.css").read_text(encoding="utf-8")
    headings = "".join(f"<div>{name}</div>" for name in IMAGES.values())
    return "\n".join(
        [
            '<!doctype html><html lang="en"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{escape(report.label)} image builds</title><style>{css}</style></head>",
            f'<body style="--zero:{scale.position(0):.4f}%">',
            header(report),
            legend(report),
            f'<div class="row head"><div>Target</div>{headings}<div>Bake</div></div>',
            *(render_row(row, scale) for row in report.rows),
            *violations(report),
            *notes(report),
            "</body></html>",
        ]
    )
