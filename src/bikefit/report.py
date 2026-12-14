import base64
from collections.abc import Sequence
from html import escape

from bikefit.analysis import MIN_USABLE_STROKES, Analysis
from bikefit.calibration import Calibration
from bikefit.metrics import Metric, summarize
from bikefit.presets import Preset
from bikefit.strokes import median_cadence_rpm
from bikefit.video import Clip


def render_report(
    clip: Clip,
    analysis: Analysis,
    calibration: Calibration | None,
    preset: Preset | None,
    extra_flags: Sequence[str] = (),
) -> str:
    """Render a self-contained HTML report: inline styles and images, nothing external."""
    tracker = analysis.tracker
    cadence = median_cadence_rpm([measured.stroke for measured in analysis.usable])
    quality = analysis.quality_pct
    dropped_pct = 100 * clip.dropped_frames / clip.expected_frames
    rows = {
        "Clip": escape(clip.path.name),
        "Frame rate": f"{clip.fps:g} fps",
        "Frames": f"{clip.frame_count} of {clip.expected_frames} ({dropped_pct:.0f}% dropped)",
        "Duration": f"{clip.duration_s:.2f} s",
        "Resolution": f"{clip.width} &times; {clip.height}",
        "Rider found": f"{analysis.tracked_frames} of {clip.frame_count} frames",
        "Pedal strokes": f"{len(analysis.usable)} usable of {len(analysis.strokes)} detected",
        "Quality score": "none" if quality is None else f"{quality:.0f}%",
        "Median cadence": "no usable strokes" if cadence is None else f"{cadence:.0f} rpm",
        "Calibration": _calibration_summary(calibration),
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
    metrics = _metrics_table(analysis, preset)
    key_figures = "\n".join(
        _figure(f"{frame.label}, {frame.timestamp_s:.2f} s", frame.jpeg)
        for frame in analysis.key_frames
    )
    figures = "\n".join(
        _figure(f"{sample.timestamp_s:.2f} s", sample.jpeg) for sample in analysis.samples
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>BikeFit report: {escape(clip.path.name)}</title>
<style>
body {{ font-family: -apple-system, system-ui, sans-serif; max-width: 40rem; margin: 2rem auto; }}
dl {{ display: grid; grid-template-columns: max-content 1fr; gap: 0.25rem 1rem; }}
dt {{ font-weight: 600; }}
dd {{ margin: 0; }}
table {{ border-collapse: collapse; }}
th, td {{ padding: 0.2rem 0.8rem; text-align: right; }}
th:first-child, td:first-child {{ text-align: left; }}
img {{ width: 100%; }}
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
<h2>Key positions</h2>
{key_figures}
<h2>Sample frames</h2>
{figures}
</body>
</html>
"""


def _metrics_table(analysis: Analysis, preset: Preset | None) -> str:
    if not analysis.usable:
        return "<p>No usable pedal strokes.</p>"
    rows = "\n".join(
        f"<tr><td>{escape(metric.value)}</td><td>{summary.median:.1f}°</td>"
        f"<td>{summary.iqr:.1f}°</td>{_target_cells(metric, summary.median, preset)}</tr>"
        for metric, summary in summarize([measured.metrics for measured in analysis.usable]).items()
    )
    target_headers = "" if preset is None else "<th>Target</th><th>Median vs target</th>"
    return (
        f"<table><tr><th>Metric</th><th>Median</th><th>IQR</th>{target_headers}</tr>\n"
        f"{rows}\n</table>\n"
        f"<p>Over {len(analysis.usable)} usable strokes. "
        f"{escape(Metric.TORSO.value)} is against the image horizontal until calibration.</p>"
    )


def _target_cells(metric: Metric, median: float, preset: Preset | None) -> str:
    if preset is None:
        return ""
    if (target := preset.ranges.get(metric)) is None:
        return "<td>none</td><td></td>"
    # Classify the median as shown, so 150.04 shown as 150.0 isn't called above 140-150.
    verdict = target.classify(round(median, 1))
    return f"<td>{target.low:g}&ndash;{target.high:g}°</td><td>{verdict.value}</td>"


def _figure(caption: str, jpeg: bytes) -> str:
    return (
        f'<figure><img alt="{escape(caption)}" '
        f'src="data:image/jpeg;base64,{base64.b64encode(jpeg).decode()}">'
        f"<figcaption>{escape(caption)}</figcaption></figure>"
    )


def _calibration_summary(calibration: Calibration | None) -> str:
    if calibration is None:
        return "none (run bikefit calibrate)"
    return (
        f"{calibration.mm_per_px:.3f} mm/px from a {calibration.wheelbase_mm:g} mm wheelbase; "
        f"axle line {calibration.tilt_deg:+.1f}° from image horizontal"
    )
