import base64
import re
from collections.abc import Sequence
from html import escape, unescape

from bikefit.analysis import MIN_USABLE_STROKES, Analysis, KeyFrame
from bikefit.bar_position import BarPosition, Cockpit, bar_position
from bikefit.calibration import BikeMeasurements, Calibration
from bikefit.comparison import (
    BAR_FIELDS,
    MEASURED_FIELDS,
    SETUP_FIELDS,
    FitTestSummary,
    combine,
    measured_change,
    multiple_changes_warning,
    not_comparable,
    power_mismatch_warning,
)
from bikefit.kops import why_not
from bikefit.metrics import Metric, Summary, summarize
from bikefit.presets import Preset
from bikefit.profile import Profile
from bikefit.recommendations import BarTarget, Recommendations
from bikefit.setup_snapshot import Setup
from bikefit.strokes import median_cadence_rpm
from bikefit.video import Clip

# Where Claude's recommendations go: they can arrive after the report, without the clip.
RECOMMENDATIONS_SLOT = "<!-- recommendations -->"
KEY_POSITIONS = "<h2>Key positions</h2>"
# A figure as `figure` writes it, with a key frame's "label, 1.23 s" caption.
_KEY_FIGURE = re.compile(
    r'<figure><img alt="([^"]*), ([0-9.]+) s" src="data:image/jpeg;base64,([^"]*)">'
)


def render_report(
    clip: Clip,
    analysis: Analysis,
    calibration: Calibration | None,
    preset: Preset | None,
    extra_flags: Sequence[str] = (),
    *,
    setup: Setup | None = None,
    previous: FitTestSummary | None = None,
    same_setup: Sequence[FitTestSummary] = (),
    clip_name: str | None = None,
    profile: Profile | None = None,
) -> str:
    """Render a self-contained HTML report: inline styles and images, nothing external.

    With a setup and the bike's previous test, it also compares the two (FR-26), and combines
    the medians of `same_setup`, the latest tests at this test's setup. The clip is
    shown as `clip_name`, the name the rider imported it under, when it differs from the file's.
    """
    shown_name = escape(clip_name or clip.path.name)
    tracker = analysis.tracker
    cadence = median_cadence_rpm([measured.stroke for measured in analysis.usable])
    quality = analysis.quality_pct
    dropped_pct = 100 * clip.dropped_frames / clip.expected_frames
    rows = {
        "Clip": shown_name,
        "Frame rate": f"{clip.fps:g} fps",
        "Frames": f"{clip.frame_count} of {clip.expected_frames} ({dropped_pct:.0f}% dropped)",
        "Duration": f"{clip.duration_s:.2f} s",
        "Resolution": f"{clip.width} &times; {clip.height}",
        "Rider found": f"{analysis.tracked_frames} of {clip.frame_count} frames",
        "Pedal strokes": f"{len(analysis.usable)} usable of {len(analysis.strokes)} detected",
        "Quality score": "none" if quality is None else f"{quality:.0f}%",
        "Median cadence": "no usable strokes" if cadence is None else f"{cadence:.0f} rpm",
        "Calibration": _calibration_summary(calibration),
        **_measurement_rows(calibration),
        "Targets": "none (choose a preset)"
        if preset is None
        else escape(f"{preset.name}: {preset.description}"),
        "Tracker": escape(f"{tracker.name} ({tracker.model})"),
        "Tracker version": escape(tracker.version),
        "Tracker settings": escape(", ".join(f"{k}={v}" for k, v in tracker.settings.items())),
    }
    items = "\n".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in rows.items())
    flags = []
    if analysis.low_confidence:
        flags.append(
            f"Low confidence: {len(analysis.usable)} usable strokes, "
            f"fewer than the {MIN_USABLE_STROKES} needed."
        )
    if calibration is not None and calibration.level_warning is not None:
        flags.append(calibration.level_warning)
    flags.extend(extra_flags)
    flag = "\n".join(f'<p class="flag">{escape(text)}</p>' for text in flags)
    metrics = _metrics_table(analysis, preset, calibration is not None, setup, profile)
    combined = _same_setup_section(analysis, same_setup, preset)
    snapshot = "" if setup is None else _setup_section(setup)
    comparison = (
        ""
        if setup is None or previous is None or calibration is None
        else _comparison_section(
            analysis, setup, calibration.measurements, previous, bool(same_setup)
        )
    )
    key_figures = "\n".join(
        figure(f"{frame.label}, {frame.timestamp_s:.2f} s", frame.jpeg)
        for frame in analysis.key_frames
    )
    figures = "\n".join(
        figure(f"{sample.timestamp_s:.2f} s", sample.jpeg) for sample in analysis.samples
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>BikeFit report: {shown_name}</title>
<style>
body {{ font-family: -apple-system, system-ui, sans-serif; max-width: 40rem; margin: 2rem auto; }}
dl {{ display: grid; grid-template-columns: max-content 1fr; gap: 0.25rem 1rem; }}
dt {{ font-weight: 600; }}
dd {{ margin: 0; }}
table {{ border-collapse: collapse; }}
th, td {{ padding: 0.2rem 0.8rem; text-align: right; white-space: pre-line; }}
th:first-child, td:first-child {{ text-align: left; }}
img {{ width: 100%; }}
.next {{ padding: 0.5rem 0.8rem; background: #e7f1ff; border-left: 4px solid #0b63ce; }}
.flag {{ padding: 0.5rem 0.8rem; background: #fff3cd; border-left: 4px solid #d39e00; }}
</style>
</head>
<body>
<h1>BikeFit report</h1>
{flag}
<dl>
{items}
</dl>
<h2>Metrics</h2>
{metrics}
{combined}
{snapshot}
{comparison}
{RECOMMENDATIONS_SLOT}
{KEY_POSITIONS}
{key_figures}
<h2>Sample frames</h2>
{figures}
</body>
</html>
"""


def key_frames(report_html: str) -> tuple[KeyFrame, ...]:
    """A stored report's BDC, TDC and 3 o'clock pictures: only reports keep them."""
    section = report_html.partition(KEY_POSITIONS)[2].partition("<h2>Sample frames</h2>")[0]
    return tuple(
        KeyFrame(unescape(label), float(time_s), base64.b64decode(jpeg))
        for label, time_s, jpeg in _KEY_FIGURE.findall(section)
    )


def complete_report(report_html: str, recommendations: Recommendations | None) -> str:
    """Fill a stored report's recommendations section (FR-29, FR-30), or mark it unavailable
    so the rider knows to regenerate it (FR-34)."""
    return report_html.replace(RECOMMENDATIONS_SLOT, _recommendations_section(recommendations))


def _recommendations_section(recommendations: Recommendations | None) -> str:
    if recommendations is None:
        return (
            "<h2>Recommendations</h2>\n"
            '<p class="flag">Unavailable: Claude gave no recommendations for this analysis. '
            "Use Regenerate recommendations on the Test tab.</p>"
        )
    credit = (
        f"<p>Suggested by Claude ({escape(recommendations.model)}) from the measurements "
        "above. Make the next change, then test again.</p>"
    )
    if not recommendations.items:
        return f"<h2>Recommendations</h2>\n<p>No changes recommended.</p>\n{credit}"
    (next_change,) = (item for item in recommendations.items if item.next_change)
    items = "\n".join(
        f"<li><strong>{escape(item.action)}</strong>"
        + (" (next change)" if item.next_change else "")
        + f"<br>{escape(item.reason)}"
        + f"<br>Addresses: {escape(', '.join(metric.value for metric in item.metrics))}</li>"
        for item in recommendations.items
    )
    bar = "" if recommendations.bar is None else _bar_section(recommendations.bar)
    return (
        "<h2>Recommendations</h2>\n"
        f'<p class="next">Next change: {escape(next_change.action)}.</p>\n'
        f"<ol>\n{items}\n</ol>\n{bar}{credit}"
    )


def _bar_section(bar: BarTarget) -> str:
    """FR-31.a: each stem and spacer combination with where the solver puts the bar."""
    forward = "forward" if round(bar.forward_mm) >= 0 else "back"
    up = "up" if round(bar.up_mm) >= 0 else "down"
    heading = (
        "<h3>Bar position</h3>\n"
        f"<p>Target: the bar {abs(round(bar.forward_mm))} mm {forward} and "
        f"{abs(round(bar.up_mm))} mm {up} from where it is now. Positions are from the top of "
        "the head tube.</p>\n"
    )
    header = (
        "<table><tr><th>Option</th><th>Stem</th><th>Spacers</th><th>Ahead</th><th>Up</th>"
        "<th>From target</th><th>Why</th></tr>\n"
    )
    if bar.head_tube_angle_deg is None or bar.current is None:
        rows = "\n".join(
            _option_row(f"{number}", option.cockpit, None, None, option.note)
            for number, option in enumerate(bar.options, start=1)
        )
        return (
            f"{heading}"
            "<p class=\"flag\">Bar positions need the bike's head tube angle and the test's stem "
            "length, stem angle and spacer stack.</p>\n"
            f"{header}{rows}\n</table>\n"
        )
    now = bar_position(bar.head_tube_angle_deg, bar.current)
    target = BarPosition(now.forward_mm + bar.forward_mm, now.up_mm + bar.up_mm)
    rows = "\n".join(
        [_option_row("Now", bar.current, now, target, "")]
        + [
            _option_row(
                f"{number}",
                option.cockpit,
                bar_position(bar.head_tube_angle_deg, option.cockpit),
                target,
                option.note,
            )
            for number, option in enumerate(bar.options, start=1)
        ]
    )
    return f"{heading}{header}{rows}\n</table>\n"


def _option_row(
    label: str,
    cockpit: Cockpit,
    place: BarPosition | None,
    target: BarPosition | None,
    note: str,
) -> str:
    stem = f"{cockpit.stem_length_mm:g} mm at {cockpit.stem_angle_deg:g}°"
    if place is None or target is None:
        where = "<td>not computed</td><td></td><td></td>"
    else:
        where = (
            f"<td>{round(place.forward_mm)} mm</td><td>{round(place.up_mm)} mm</td>"
            f"<td>{round(place.distance_to(target))} mm</td>"
        )
    return (
        f"<tr><td>{label}</td><td>{stem}</td><td>{cockpit.spacer_stack_mm:g} mm</td>"
        f"{where}<td>{escape(note)}</td></tr>"
    )


def _setup_section(setup: Setup) -> str:
    """FR-5: what the rider typed in for this test."""
    rows = "\n".join(
        _row(label, setup_value(getattr(setup, name), unit))
        for name, (label, unit) in SETUP_FIELDS.items()
    )
    return f"<h2>Setup</h2>\n<table>\n{rows}\n</table>"


def _same_setup_section(
    analysis: Analysis, same_setup: Sequence[FitTestSummary], preset: Preset | None
) -> str:
    """FR-26 amendment: one run's median isn't enough to act on."""
    if not same_setup or not analysis.usable:
        return ""
    medians = {m: s.median for m, s in summarize([u.metrics for u in analysis.usable]).items()}
    combined = combine(same_setup, medians)
    rows = "\n".join(
        f"<tr><td>{escape(metric.value)}</td><td>{metric.shown(medians[metric])}</td>"
        f"<td>{metric.shown(both.median)}</td>"
        f"<td>{metric.shown(both.low)} to {metric.shown(both.high)}</td><td>{both.tests}</td>"
        f"{_target_cells(metric, both.median, preset)}</tr>"
        for metric, both in combined.items()
    )
    dates = ", ".join(f"{test.created_at:%Y-%m-%d %H:%M}" for test in same_setup)
    target_headers = "" if preset is None else "<th>Target</th><th>Combined vs target</th>"
    return (
        "<h2>Same setup</h2>\n"
        f"<p>This setup was also tested {len(same_setup)} "
        f"{'time' if len(same_setup) == 1 else 'times'} just before: {dates}. Each combined "
        "median is the median of the medians of the tests that measured the metric; the range "
        "spans them. Differences inside the range are run-to-run variation, not the setup.</p>\n"
        "<table><tr><th>Metric</th><th>This test</th><th>Combined</th><th>Range</th><th>Tests</th>"
        f"{target_headers}</tr>\n{rows}\n</table>"
    )


def _comparison_section(
    analysis: Analysis,
    setup: Setup,
    measured: BikeMeasurements,
    previous: FitTestSummary,
    same_setup: bool,
) -> str:
    warnings = [
        warning
        for warning in (
            power_mismatch_warning(previous.setup, setup),
            multiple_changes_warning(previous.setup, setup, previous.measurements, measured),
        )
        if warning is not None
    ]
    measured_rows = [
        _row(
            label,
            f"{round(getattr(previous.measurements, name))} mm",
            f"{round(getattr(measured, name))} mm",
            not_comparable(measured) if change is None else f"{change:+d} mm",
        )
        for name, label in MEASURED_FIELDS.items()
        for change in [measured_change(name, previous.measurements, measured)]
    ]
    setup_rows = (
        "\n".join(measured_rows)
        + "\n"
        + "\n".join(
            _row(
                label,
                setup_value(getattr(previous.setup, name), unit),
                setup_value(getattr(setup, name), unit),
                setup_change(getattr(previous.setup, name), getattr(setup, name), unit),
            )
            for name, (label, unit) in SETUP_FIELDS.items()
        )
    )
    medians = (
        {m: s.median for m, s in summarize([u.metrics for u in analysis.usable]).items()}
        if analysis.usable
        else {}
    )
    metric_rows = "\n".join(
        _row(
            metric.value,
            median_text(metric, previous.metrics.get(metric), bool(previous.metrics)),
            median_text(metric, medians.get(metric), bool(medians)),
            median_change(metric, previous.metrics.get(metric), medians.get(metric)),
        )
        for metric in Metric
    )
    return (
        "<h2>Since the previous test</h2>\n"
        + "".join(f'<p class="flag">{escape(warning)}</p>\n' for warning in warnings)
        + f"<p>Previous test: {previous.created_at:%Y-%m-%d %H:%M}.</p>\n"
        + (
            "<p>Same setup as the previous test: these differences are run-to-run variation.</p>\n"
            if same_setup
            else ""
        )
        + "<table><tr><th>Setup</th><th>Previous</th><th>This test</th><th>Change</th></tr>\n"
        f"{setup_rows}\n</table>\n"
        "<table><tr><th>Metric median</th><th>Previous</th><th>This test</th><th>Change</th></tr>\n"
        f"{metric_rows}\n</table>"
    )


def _row(*cells: str) -> str:
    return "<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>"


def setup_value(value: float | str | None, unit: str) -> str:
    if value is None or value == "":
        return "not recorded"
    return f"{value:g} {unit}" if isinstance(value, int | float) else value


def setup_change(before: float | str | None, after: float | str | None, unit: str) -> str:
    if before == after:
        return "no change"
    if isinstance(before, int | float) and isinstance(after, int | float):
        return f"{after - before:+g} {unit}"
    return "changed"


def median_text(metric: Metric, summary: Summary | float | None, any_strokes: bool) -> str:
    value = summary.median if isinstance(summary, Summary) else summary
    if value is None:
        return "not measured" if any_strokes else "no usable strokes"
    return metric.shown(value)


def median_change(metric: Metric, before: Summary | None, after: float | None) -> str:
    if before is None or after is None:
        return ""
    # From the medians as shown, so the change matches the two numbers beside it.
    return metric.shown(round(after, 1) - round(before.median, 1), signed=True)


def _metrics_table(
    analysis: Analysis,
    preset: Preset | None,
    calibrated: bool,
    setup: Setup | None,
    profile: Profile | None,
) -> str:
    if not analysis.usable:
        return "<p>No usable pedal strokes.</p>"
    summaries = summarize([measured.metrics for measured in analysis.usable])
    rows = "\n".join(
        f"<tr><td>{escape(metric.value)}</td><td>{metric.shown(summary.median)}</td>"
        f"<td>{metric.shown(summary.iqr)}</td>{_target_cells(metric, summary.median, preset)}</tr>"
        for metric, summary in summaries.items()
    )
    target_headers = "" if preset is None else "<th>Target</th><th>Median vs target</th>"
    return (
        f"<table><tr><th>Metric</th><th>Median</th><th>IQR</th>{target_headers}</tr>\n"
        f"{rows}\n</table>\n"
        f"<p>Over {len(analysis.usable)} usable strokes. "
        f"{escape(Metric.TORSO.value)} is against "
        + ("the axle line." if calibrated else "the image horizontal until calibration.")
        + _kops_note(analysis, setup, profile)
        + "</p>"
    )


def _kops_note(analysis: Analysis, setup: Setup | None, profile: Profile | None) -> str:
    """FR-18: what the KOPS offset means and how many strokes it covers, or why there's none."""
    if setup is None:
        return ""
    if (needs := why_not(setup, profile)) is not None:
        return f" The KOPS offset needs {needs}."
    measured = sum(Metric.KOPS in stroke.metrics for stroke in analysis.usable)
    if measured == 0:
        return " No KOPS offset: the knee was unsure at 3 o'clock in every stroke."
    note = " The KOPS offset is the knee ahead (+) or behind (-) the pedal spindle at 3 o'clock"
    if measured == len(analysis.usable):
        return note + "."
    note += f", over {measured} of these strokes: the knee was unsure at 3 o'clock in the rest."
    if measured < MIN_USABLE_STROKES:
        note += f" Under {MIN_USABLE_STROKES} strokes, its median is low-confidence (FR-21)."
    return note


def _target_cells(metric: Metric, median: float, preset: Preset | None) -> str:
    if preset is None:
        return ""
    if (target := preset.ranges.get(metric)) is None:
        return "<td>none</td><td></td>"
    # Classify the median as shown, so 150.04 shown as 150.0 isn't called above 140-150.
    verdict = target.classify(round(median, 1))
    return f"<td>{target.low:g}&ndash;{target.high:g}{metric.suffix}</td><td>{verdict.value}</td>"


def figure(caption: str, jpeg: bytes) -> str:
    return (
        f'<figure><img alt="{escape(caption)}" '
        f'src="data:image/jpeg;base64,{base64.b64encode(jpeg).decode()}">'
        f"<figcaption>{escape(caption)}</figcaption></figure>"
    )


def _measurement_rows(calibration: Calibration | None) -> dict[str, str]:
    """FR-10, to the whole mm: clicks are good to 5 mm (NFR-4)."""
    if calibration is None:
        return {}
    measured = calibration.measurements
    return {
        label: f"{round(getattr(measured, name))} mm"
        + (f", to the {measured.bar_point.value}" if name in BAR_FIELDS else "")
        for name, label in MEASURED_FIELDS.items()
    }


def _calibration_summary(calibration: Calibration | None) -> str:
    if calibration is None:
        return "none (run bikefit calibrate)"
    return (
        f"{calibration.mm_per_px:.3f} mm/px from a {calibration.wheelbase_mm:g} mm wheelbase; "
        f"axle line {calibration.tilt_deg:+.1f}° from image horizontal"
    )
