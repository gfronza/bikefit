# GRILL: bike-fit v1 decisions

Decisions from `/ds-grill-me` on 2026-12-11, building on `EXPLORE.md` (round 2). Each entry gives
the question, the answer, and the reason. Trivial or obvious choices are left out.

## Stack and app shape

**Which language and app shape?** Python.
Stickers (the plan at the time) and pose models both run live in Python on Apple Silicon. The
official Anthropic SDK and numpy/scipy make tuning faster than in Swift.

**How does video get into v1?** Tune on recorded clips, then add live before calling v1 done.
Recorded files and live cameras go through one input interface, so live is a new input source
rather than a rewrite. Clips are how the analysis gets tuned anyway, and live removes AirDrop from
the daily loop.

**What kind of UI?** A PySide6 desktop app, plus a standalone HTML report for each test.
A native window handles the live overlay and capture well. HTML reports are easy to keep and
share. A local web app was rejected (two halves, lag on the live feed), and so was a bare CLI
(unpleasant to use every day).

**Which camera is primary?** iPhone through Continuity Camera, 1× lens.
It has little lens distortion and shows up as a normal macOS camera. 240 fps recorded clips from
the same phone use the same calibration. The Insta360 GO 3S is ultra-wide and would need a
distortion calibration.

## Measurement

**Stickers or markerless?** Markerless for v1, with zero stickers on body or bike. *This reverses
an earlier answer.*
You first chose matte neon stickers on the body, with stickers on the bike for scale, and later
asked for markerless mode with full parity. When asked how sticker and markerless tests should be
compared, you dropped stickers altogether. Stickers are deferred. The tracker sits behind an
interface so stickers can come back as another tracker.

**Which pose model?** MediaPipe Pose: the light model for live view, the heavy model for capture
analysis.
Amended 2026-12-14: the heavy model serves live view too. On the iPhone feed it showed 60 fps
at 70 ms median and 94 ms worst from capture to overlay (NFR-1 asks 24 fps and 200 ms), so the
light model's speed isn't needed, and one model keeps live angles consistent with the analysis.
It has 33 landmarks including heel and toe, so ankle angle works (Apple Vision has no foot
points). It installs with pip and runs well on Apple Silicon. RTMPose stays as a possible swap.

**Views?** Side view only in v1, one side per bike.
That covers saddle height, setback, reach, drop and every joint angle, which is most of what
you'll adjust yourself. Front view and knee tracking move to v2.

**How strict about capture quality?** Gate on landmark confidence.
Low-confidence landmarks are ignored and each stroke is smoothed. Strokes with poor tracking are
dropped, and the report gives the median, the spread and a quality score. A test with fewer than
15 usable strokes is flagged. Markerless jitter (blur at the bottom of the stroke, loose
clothing, the far leg in view) would otherwise bias the results.

**How do you get mm without stickers?** Click points on a still frame, scaled by the wheelbase.
You click both axles, the bottom bracket, the saddle top and the bars or hoods. The scale is the
wheelbase from the geometry Claude extracted, or one you type in. The bike doesn't move on the
trainer, so one calibration frame is valid for the whole test. Edge case: with a direct-drive
trainer, click the trainer's axle instead of a wheel.

**Depth difference between the bike plane and the body?** The scale is set in the bike's plane,
and body positions get a perspective correction from the camera distance (entered with a tape
measure at setup).
Body landmarks sit about 10–15 cm closer to the camera than the bike's centre plane, so a single
scale would be several percent off for one of them. Angles aren't affected.

**Accepted limitation:** markerless accuracy is roughly ±3–5° per joint. MediaPipe's "hip" is not
the greater trochanter, so treat hip and torso angles as trends between your own tests, not as
absolute fit numbers.

## Test protocol and data

**What does a test look like?** A guided, fixed sequence: click calibration, a 2-minute warm-up
with live view, then a 45 s capture at your usual cadence. Cadence is recorded and flagged if
it's off.
A fixed sequence is what makes before → after comparisons mean something.

**Fit targets?** Editable YAML presets for road endurance, aggressive road and gravel. Claude can
see which preset is active.
Fit schools disagree on target ranges, so they belong in data you can edit, not in code.

**History?** A full timeline per bike in SQLite: rider profile, bikes, a setup snapshot per test,
and the tests.
A fit loop you run yourself depends on seeing which change helped.

**Keep video?** Yes, clips are kept by default (about 100–500 MB per test) and can be pruned in
Settings.
Without stickers, only the original video can be re-measured by a better pose model later. Saved
landmark tracks are tied to the model that produced them.

**How is the bike setup recorded?** Measured values plus fields you edit.
Saddle height, setback and reach/drop come from the click calibration. Stem, spacers, crank
length and saddle model carry over from the last test until you change them.

## Claude

**What does Claude do in v1?** Four things:
1. Reads geometry from a URL, PDF or screenshot into structured data.
2. Writes ranked recommendations.
3. Suggests components and fits you onto a new frame.
4. Explains changes between tests.

Every number comes from regular code (angles, trigonometry). Claude interprets and explains, it
doesn't measure. Asking it to read angles from video frames was rejected: not precise and not
repeatable.

**Change discipline?** Claude ranks every recommendation and marks the one change to make before
the next test. The app flags tests where several setup fields changed at once.
Changing one variable per test is standard fitting practice, and it keeps cause and effect
readable in the history.

**Which model?** `claude-opus-5-5` for every call, with the model ID in config.
A fit session makes only a handful of calls, so cost is negligible and one model keeps things
simple.

**Where does the API key live?** The macOS Keychain (through the `keyring` library), falling back
to `ANTHROPIC_API_KEY`.
That keeps the plain-text secret off disk.

## Trainer setup (added during `/ds-spec`)

**Test rig?** A Wahoo Kickr Core 2 (direct drive, rear wheel off). Click the trainer's axle as
the rear axle point. Wheelbase stays valid as the scale because it's a property of the frame.

**What counts as "horizontal"?** The line through the two axle points ("road horizontal"), not
the camera image.
A direct-drive trainer may pitch the bike a degree or two, and the camera may be slightly rolled.
On the road both axles sit at the same height, so the axle line gives road-equivalent torso
angle, setback, reach and drop. The level warning stays, as advice to level the bike.

**Load during a test?** A fixed power held in ERG mode, set from the Wahoo app or Zwift. A
standard test power is stored in the rider profile and the actual power on each test. Tests more
than 5 W off are flagged, and so are comparisons between tests more than 5 W apart.
Pedalling style (ankle movement, hip rocking, where you sit on the saddle) changes with load, so
tests are only comparable at the same power. The app doesn't talk to the trainer in v1.

**Help with manual measurements?** Every value you measure or click by hand gets an illustrated
guide: rider height and inseam, stem length and angle, spacers, crank length, wheelbase, camera
distance, power, the tape-measure check, the six calibration points, and camera setup. Values
outside typical ranges get a warning you can confirm past.
You fit alone, so the guides make sure every measurement is taken the same way every time.
Illustrations are original drawings bundled with the app (they work offline), and you can swap in
your own photos.

## Out of v1

- Sticker markers (reversed in favour of markerless; tracker interface kept open for them)
- Front view and knee tracking
- Power and cadence sensors (cadence comes from the video)
- Cleat and saddle-pressure analysis
