# BikeFit

BikeFit is a personal, markerless bike-fit tool for macOS. It analyzes side-view
video of a rider on a trainer to help compare riding positions over time.
The project includes a desktop app and a CLI for clip analysis and calibration.
Pose tracking uses MediaPipe; the CLI can produce an HTML report.

## Requirements

- macOS on Apple Silicon
- Python 3.14 and [uv](https://docs.astral.sh/uv/)
- A side-view MOV or MP4 clip for analysis, or a camera for live capture

## Getting started

Clone the repository, install the project environment, and start the desktop app:

```sh
git clone https://github.com/gfronza/bikefit.git
cd bikefit
uv sync
uv run bikefit-app
```

## Command line

The CLI can analyze a clip or help calibrate bike points on a still frame:

```sh
uv run bikefit --help
uv run bikefit analyze path/to/clip.mov --side left
uv run bikefit calibrate --help
```

Run `uv run bikefit analyze --help` for available options, including the rider
side and target preset.

## Development

```sh
uv run pytest
uv run ruff check .
uv run mypy src
```

## Status

BikeFit is under development. Real-bike validation is still open, and results
depend on camera placement and calibration. See [SPEC.md](SPEC.md) for the
project scope and open questions.

## Data and privacy
The desktop database is stored under `~/Library/Application Support/BikeFit`.
Optional Claude-powered explanations use an Anthropic API key and send fit data to Anthropic.
