import base64
from html import escape

from bikefit.analysis import Analysis
from bikefit.strokes import median_cadence_rpm
from bikefit.video import Clip


def render_report(clip: Clip, analysis: Analysis) -> str:
    """Render a self-contained HTML report: inline styles and images, nothing external."""
    tracker = analysis.tracker
    cadence = median_cadence_rpm(analysis.strokes)
    dropped_pct = 100 * clip.dropped_frames / clip.expected_frames
    rows = {
        "Clip": escape(clip.path.name),
        "Frame rate": f"{clip.fps:g} fps",
        "Frames": f"{clip.frame_count} of {clip.expected_frames} ({dropped_pct:.0f}% dropped)",
        "Duration": f"{clip.duration_s:.2f} s",
        "Resolution": f"{clip.width} &times; {clip.height}",
        "Rider found": f"{analysis.tracked_frames} of {clip.frame_count} frames",
        "Pedal strokes": str(len(analysis.strokes)),
        "Median cadence": "none detected" if cadence is None else f"{cadence:.0f} rpm",
        "Tracker": escape(f"{tracker.name} ({tracker.model})"),
        "Tracker version": escape(tracker.version),
        "Tracker settings": escape(", ".join(f"{k}={v}" for k, v in tracker.settings.items())),
    }
    items = "\n".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in rows.items())
    figures = "\n".join(
        f'<figure><img alt="Frame at {sample.timestamp_s:.2f} s" '
        f'src="data:image/jpeg;base64,{base64.b64encode(sample.jpeg).decode()}">'
        f"<figcaption>{sample.timestamp_s:.2f} s</figcaption></figure>"
        for sample in analysis.samples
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
img {{ width: 100%; }}
</style>
</head>
<body>
<h1>BikeFit report</h1>
<dl>
{items}
</dl>
<h2>Sample frames</h2>
{figures}
</body>
</html>
"""
