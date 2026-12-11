from html import escape

from bikefit.video import Clip


def render_report(clip: Clip) -> str:
    """Render a self-contained HTML report: inline styles, no external resources."""
    rows = {
        "Clip": escape(clip.path.name),
        "Frame rate": f"{clip.fps:g} fps",
        "Frames": str(clip.frame_count),
        "Duration": f"{clip.duration_s:.2f} s",
        "Resolution": f"{clip.width} &times; {clip.height}",
    }
    items = "\n".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in rows.items())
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
</style>
</head>
<body>
<h1>BikeFit report</h1>
<dl>
{items}
</dl>
</body>
</html>
"""
