# EXPLORE: personal bike-fit software (computer vision + Claude), macOS (round 2)

> Scratchpad from `/ds-explore`. These are suggestions, not decisions. Feed it into `/ds-grill-me`.
> Written from what I already know, without searching the web (`--web` was not used). Two things
> are marked *verify*: the Insta360 GO 3S webcam frame rate and its lens modes.

## What you've told me so far

- **Markers: yes.** Coloured stickers on body landmarks. Markerless pose detection becomes a
  fallback or a helper at most.
- **Workflow: a fit test loop you run yourself.** Run the test, get a report, adjust the bike,
  run it again. **Live feedback would be nice but isn't needed for v1.**
- **Cameras:** iPhone (high frame rate and resolution) and an Insta360 GO 3S. Either can be a
  webcam for a live feed, or you can record video.
- **Your worry:** syncing recorded video with everything else sounds tedious.

## What this changes

1. **Markers make live tracking cheap.** Finding coloured blobs with OpenCV takes only a
   millisecond or two per frame on Apple Silicon. That's easily real-time at 60 fps, in Python as
   much as Swift. Live feedback is no longer a reason to go native.
2. **Markers remove the native app's biggest weakness.** Apple Vision has no toe or heel points,
   but a sticker on the 5th metatarsal gives the ankle angle anyway. The real choice between
   Python and Swift is now about **language and feel**, not what each can measure.
3. **Syncing is mostly a non-issue.** With **one camera per test** (side view) there's nothing to
   sync. Syncing only matters for two simultaneous cameras (side plus front). You can avoid that
   by doing the front view as a **separate short test**, because front-view metrics (knee
   tracking) don't need to line up with side-view frames. The real friction with recorded video
   is **getting the file onto the Mac** (AirDrop, Image Capture, finding the file), not syncing
   it. That can be automated (see below) or skipped entirely with a live camera.
4. **You need less frame rate than you might think.** The knee is straightest near the bottom of
   the stroke, where the angle changes very slowly. At 90 rpm and 60 fps you get about 40 frames
   per crank turn, and the error from sampling is well under 1°. Taking the median over 20+
   strokes absorbs the rest. **Motion blur matters more than frame rate.** Markers on the foot
   smear unless the shutter is fast, so **bright, even lighting** is part of the setup. 120/240 fps
   recording helps mainly because it forces a fast shutter.
5. **Lens distortion is a hidden risk with the GO 3S.** It's an ultra-wide action camera, and
   barrel distortion bends straight lines, which skews angles away from the centre of the frame.
   Use its linear or distortion-corrected mode if webcam mode offers one (*verify*). Or calibrate
   once with a printed checkerboard (OpenCV `calibrateCamera`) and correct each frame. On the
   iPhone, use the **1× main lens**, not 0.5× ultra-wide.

## Things every option shares

- **Body markers (side facing the camera):** shoulder (acromion), elbow (lateral epicondyle),
  wrist (ulnar styloid), hip (greater trochanter), knee (lateral femoral condyle), ankle (lateral
  malleolus), foot (5th metatarsal head, or heel plus toe).
- **Bike markers:** these unlock real measurements, not just angles.
  - Two stickers a measured distance apart on the frame (e.g. top tube) give pixel-to-mm scale.
  - Markers at the bottom bracket, saddle clamp or nose, and bar top or hoods let you measure
    saddle height, setback, and saddle-to-bar reach and drop directly from the image. These are
    the same numbers the geometry math needs.
- **Marker type:**
  - **Matte neon dots** (~15–20 mm) are cheap. They depend on colour, so watch clothing and
    background.
  - **Retroreflective dots** with a light next to the lens show up as bright, near-white blobs in
    almost any setting. This is how professional marker systems get robust tracking.
- **Labelling markers:** decide which blob is which from body layout (hip is top-rear, ankle is
  lowest, and so on), keep the labels from frame to frame with nearest-neighbour or a Kalman
  filter, and confirm in a short **calibration step** at the start of each test: click to confirm
  labels on the first frame.
- **Test protocol in the software:**
  1. Calibrate (scale, labels).
  2. Warm up.
  3. Capture 30–60 s at steady cadence.
  4. Detect pedal strokes.
  5. Measure each stroke at bottom dead centre, top dead centre and 3 o'clock.
  6. Take the median and spread.
  7. Write the report.
- **Every test is saved** (SQLite or JSON per bike) with the bike's current settings, so the
  report can show **before → after** and the effect of each change. This is the core of a fit
  loop you run yourself.
- **Claude's role (unchanged from round 1):** turning spec pages, PDFs or screenshots into
  structured geometry, plus explaining the changes. The angles and fit math stay deterministic
  code. Default model `claude-opus-5-5`.

---

## Options

### Option 1: Python, recorded video first, live mode later on the same engine

**Summary:** v1 analyzes a clip, and the input is abstracted (`FileSource` / `CameraSource`). Live
mode later is mostly a new input source plus an overlay window, not a rewrite.

- **Capture friction fix:** watch a folder. AirDrop or iCloud Drive drops the iPhone clip into a
  folder, and the app picks it up and analyzes it automatically. Recording on the iPhone at
  240/120 fps also gets you a fast shutter for free.
- **Trade-offs**
  - + Fastest to build and to get right. You can tune detection on saved clips again and again,
    and old clips can be re-analyzed after tuning.
  - + Best image quality: high frame rate, sharp markers, no webcam-mode compression or auto
    exposure.
  - − Each test means a phone-to-Mac transfer. The watched folder reduces this but doesn't
    remove it.
  - − Live mode comes later.
- **Pick it when:** you want trustworthy numbers soon and can accept "record → AirDrop → report"
  for now.
- **Effort / risk:** Low. Lowest risk of the three.

### Option 2: Python, live first (iPhone or GO 3S as a webcam), with "capture" producing the report

**Summary:** An OpenCV or PySide6 window shows the live feed with marker overlay and rolling
angles. Pressing **Capture** records N seconds from the same stream and runs the full analysis
and report.

- **Trade-offs**
  - + No file transfers at all. You also get the live loop you'd prefer, right away. Adjust the
    saddle, glance at the knee angle, then capture properly.
  - + The same code also analyzes files, so you can always add recorded high-fps analysis for
    precision.
  - − Webcam feeds are usually 30–60 fps with auto exposure. With Continuity Camera, OpenCV may
    not let you set shutter speed, so lighting has to make up for it. Expect more blur than with
    recorded 240 fps.
  - − More moving parts on day one: camera selection, the frame-grab loop, UI threading.
  - − The GO 3S may be locked to wide/fisheye in webcam mode, which forces a calibration step
    (*verify*).
- **Pick it when:** you'd rather put a bit more into setup up front to never transfer files, and
  live feedback matters to you even at v1.
- **Effort / risk:** Low–medium. The risk is camera plumbing and exposure, not the measurement
  itself.

### Option 3: Native SwiftUI app, live first (AVFoundation + Core Image/Vision blob tracking)

**Summary:** A Mac-native app with direct camera control. AVFoundation can set exposure and frame
rate on supported devices. Marker tracking uses Core Image, Metal or Accelerate, and Claude is
called over raw HTTP.

- **Trade-offs**
  - + The most polished live experience, and the best control over the camera (shutter speed
    especially, where the device exposes it).
  - + With markers, Apple Vision's missing foot points no longer matter.
  - − There's no OpenCV-style toolkit at hand, so blob tracking, filtering and camera
    calibration are more hand work. Signal processing and charts take longer to iterate on.
  - − No official Claude SDK for Swift, so you write the HTTP, JSON schema and error handling
    yourself.
  - − The slowest path to a first report you can trust.
- **Pick it when:** you know Swift or want the project to be a Swift learning vehicle, and native
  polish matters to you.
- **Effort / risk:** Medium–high.

---

## At a glance

| | 1: Python, file first | 2: Python, live first | 3: Swift, live first |
|---|---|---|---|
| First trustworthy report | Fastest | Fast | Slowest |
| Live feedback | Later (same engine) | Day one | Day one |
| File transfer each test | Yes (watched folder) | No | No |
| Image quality and blur | Best (240 fps) | Depends on lighting | Good (exposure control) |
| Claude integration | Official SDK | Official SDK | Raw HTTP |
| Camera-plumbing risk | None | Medium | Medium |

**My lean (your call):** **Option 2 with Option 1's input abstraction.** Build the analysis engine
against saved clips first, because that's how you'll tune it anyway. Then add the live window
with Capture as soon as the numbers look right, so the fit test loop never needs AirDrop. Keep
iPhone recording at 240 fps as a "precision test" path through the same engine. Only consider
Swift if the live window in Python feels clunky in daily use.

---

## Open questions for `/ds-grill-me`

1. **Language:** Python, Swift, or no preference? With markers, this is now the main thing
   separating Option 3 from Options 1 and 2.
2. **Marker type:** matte neon dots or retroreflective dots plus a light by the lens? Can you
   control the room's lighting (a fixed spot in your pain cave)?
3. **Bike markers and scale:** do you want measurements in mm (saddle height, setback, reach and
   drop from the image)? That needs bike markers plus a scale reference. Or are body angles enough
   for v1?
4. **Front view:** include a separate front-view test (knee tracking) in v1, or side view only?
5. **Which camera is primary for live:** iPhone through Continuity Camera or the GO 3S? Can the
   GO 3S do a linear (distortion-free) mode as a webcam? If not, are you OK with a one-time
   checkerboard calibration?
6. **Capture length and cadence:** a fixed protocol (e.g. 45 s at ~90 rpm, at endurance power)
   so tests are comparable?
7. **Claude's scope in v1:**
   - (a) geometry extraction only
   - (b) plus written recommendations
   - (c) plus component suggestions and "fit me onto this new frame"

   Which inputs: manufacturer URLs, PDFs, screenshots?
8. **Fit targets:** which discipline presets (road endurance, aggressive road, TT/tri, gravel,
   MTB)? Any limits from flexibility or injuries to encode?
9. **History:** compare only against the previous test, or keep a full timeline per bike?
10. **API key storage:** macOS Keychain or an env var? Default `claude-opus-5-5` or a cheaper
    tier?
11. **Explicitly out of v1?** Cleat position, saddle pressure, power or cadence sensor data.
