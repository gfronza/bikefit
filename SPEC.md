# Specification: BikeFit, a personal markerless bike-fit tool (v1)

Source decisions: `GRILL.md` (2026-12-11). Background: `EXPLORE.md`.

## Problem

A cyclist fitting their own bike has no objective way to see how a change (saddle height, setback,
stem, spacers) affects their position on the bike. They also struggle to turn manufacturer
geometry into concrete component choices. Professional fits are expensive and one-off. BikeFit
lets one rider film themselves on a trainer with an iPhone and get repeatable joint-angle and
bike-position measurements. Each test is compared with targets and with earlier tests, and Claude
reads geometry and explains what to change next. That makes fitting a repeatable loop the rider
runs alone: test → adjust → test again.

## Scope

**In scope (v1)**
- macOS desktop app for one rider on one Mac.
- Tests ridden on a fixed direct-drive trainer (the rider's Wahoo Kickr Core 2), rear wheel off,
  at a fixed power set in ERG mode from the trainer's own app (Wahoo app or Zwift).
- Markerless body tracking from video: no stickers on body or bike.
- Side-view tests, one filmed side per bike.
- Live camera view (iPhone through Continuity Camera) with a skeleton overlay and live angles.
- Importing recorded clips (including iPhone 120/240 fps).
- Click calibration on a still frame for bike points and scale (wheelbase-based).
- Illustrated guides for everything the rider measures or clicks by hand: rider and bike
  measurements, calibration points, camera setup.
- Pedal-stroke detection, per-stroke joint metrics, medians and spread, quality gating.
- Editable fit-target presets.
- Test history per bike, with comparisons, trends and stored clips.
- Standalone HTML report per test.
- Claude features:
  - geometry extraction
  - ranked recommendations with a single "next change"
  - component and new-frame suggestions checked by a deterministic solver
  - explanations of test-to-test changes

**Out of scope (v1)**
- Sticker or marker tracking. The tracker interface must allow adding it later.
- Front-view tests and knee-tracking analysis.
- Communicating with power meters, trainers (including controlling ERG mode or reading the
  Kickr's power and cadence), and Bluetooth or ANT+ cadence sensors. Test power is entered by
  hand.
- Cleat-position and saddle-pressure analysis.
- Multiple riders, cloud sync, Windows, Linux, iOS.
- Claude measuring anything from images of the rider.

## Users

- **Rider-fitter (the only user).** Rides on a trainer and adjusts their own bike. Needs to:
  - record a standard fit test
  - see where each metric sits against targets
  - learn which single change to make next
  - check whether the last change helped
  - work out components for the current bike or a new frame from its geometry

## Functional Requirements

### Definitions

All joint angles are **interior angles in degrees** (180° = fully straight), measured in the image
plane on the filmed side.

**Road horizontal** is the line through the two clicked axle points. On the road both axles sit at
the same height, so this line is road level even when the trainer pitches the bike or the camera
is slightly rolled. Every "horizontal" and "vertical" below is relative to road horizontal
(vertical = perpendicular to it), never to the image axes.

| Term | Definition |
|---|---|
| Knee angle | hip–knee–ankle |
| Hip angle | shoulder–hip–knee |
| Torso angle | hip→shoulder line against road horizontal |
| Shoulder angle | hip–shoulder–elbow |
| Elbow angle | shoulder–elbow–wrist |
| Ankle angle | knee–ankle–foot (toe landmark) |
| BDC / TDC | Bottom / top dead centre. The frame in each stroke where the ankle is farthest from / closest to the hip. |
| 3 o'clock | The frame in each stroke where the foot is farthest forward. |
| Stroke | One full crank revolution, BDC to BDC. |
| Saddle height | Straight-line distance from bottom bracket (BB) centre to the clicked saddle-top point. |
| Saddle setback | Horizontal distance from BB centre to the clicked saddle-nose point. Positive means behind the BB. |
| Saddle-to-bar reach / drop | Horizontal / vertical distance from saddle nose to the clicked bar contact point. Drop is positive when the bar is below the saddle. Amended 2026-12-16: now saddle-to-hood reach / drop, to the clicked front tip of the brake hood (FR-7). |
| KOPS offset | Horizontal distance from the knee landmark to the pedal spindle at 3 o'clock. Positive means the knee is ahead of the spindle. |

Amended 2026-12-13: 3 o'clock is the frame where the **ankle** is farthest forward, not the toe.
Reason: toes point down late in the downstroke, so on a real clip the toe peaked ~90 ms (about
4:30 on the crank) after the crank was horizontal, which would skew KOPS (FR-18).

### Rider profile and bikes

- **FR-1:** The system shall store one rider profile:
  - height
  - inseam
  - target cadence (rpm)
  - standard test power (W)
  - discipline
  - flexibility notes
  - injury notes
  - Amended 2026-12-15: also hip width (mm), optional: straight across the widest part of the
    hips. It sets the body-plane offset of FR-11.
- **FR-2:** The system shall store any number of bikes, each with:
  - a name
  - a filmed side (left or right)
  - an active target preset
  - geometry for one frame size
- **FR-3:** The system shall extract frame geometry with Claude from a URL, a PDF or an image,
  for a size the user picks. Fields:
  - stack
  - reach
  - seat tube angle
  - head tube angle
  - head tube length
  - wheelbase
  - BB drop
  - seat tube length
  - fork rake/offset
  - FR-3.a: The system shall leave empty, and flag, any field not present in the source. It shall
    not estimate missing fields.
  - FR-3.b: The system shall save extracted geometry only after the user reviews and confirms it.
- **FR-4:** The system shall let the user enter and edit every geometry field by hand.

### Setup snapshot

- **FR-5:** The system shall store a setup snapshot with every test.
  - Measured fields:
    - saddle height
    - saddle setback
    - saddle-to-bar reach
    - saddle-to-bar drop
  - Manual fields:
    - stem length
    - stem angle
    - spacer stack height
    - crank length
    - saddle model
    - test power (W): the ERG target the trainer held during capture
    - free-text notes
  - Amended 2026-12-15: the user shall be able to correct a saved test's manual fields without
    saving a new test. Values outside their typical range are confirmed as for a new test
    (FR-45). The test's stored report and recommendations keep the values they were made from
    until the test is re-analyzed (FR-38). Explanations, re-analyses and the next test's
    prefill (FR-6) use the corrected values. Reason: on the rider's first real tests, notes
    carried forward unchanged, so the record didn't say what had changed.
  - Amended 2026-12-15: the manual fields also include camera distance D (mm), optional, as
    FR-11 defines it. It belongs to the capture, not the rider's position, so it never counts
    as a setup change (FR-27).
    - Amended 2026-12-15: recommendations regenerated after a correction (FR-34) also use the
      corrected values, while the report's setup section keeps the old ones until a
      re-analysis. A test whose clip is deleted keeps them for good.
- **FR-6:** The system shall prefill the manual setup fields of a new test from the most recent
  test of the same bike.

### Calibration

- **FR-7:** The system shall present a still calibration frame for each test. On it, the user
  clicks:
  - rear axle
  - front axle
  - BB centre
  - saddle top
  - saddle nose
  - bar contact point
  - Amended 2026-12-15: beside the frame, a magnifier shows the frame's own pixels around the
    pointer at 4 times their size, with a crosshair on the point a click would set. The arrow
    keys move the last click by one frame pixel, and the magnifier then centres on that click.
    Reason: the frame is shown at about half size, so a click lands only to about 2 frame
    pixels. On the rider's first real tests the axle line's angle varied by 0.8° between
    calibrations of the same bike, and each 0.1° moved setback by about 1.1 mm.
  - Amended 2026-12-16: the last click is the front tip of the brake hood, not the bar contact
    point. Calibrations made before keep their clicks and are marked as clicked at the top of
    the hood. Reach and drop are compared only between tests clicked at the same point;
    otherwise the comparison shows them as not comparable and they don't count as a change
    (FR-27, FR-33). Reason: the top of the hood is under the rider's palm, so its spot can't be
    found twice; on the rider's tests reach varied by 6 to 16 mm with nothing moved. The tip
    is a sharp corner that stays visible ahead of the hand.
- **FR-8:** The system shall compute the scale in mm per pixel as the wheelbase divided by the
  pixel distance between the two axle points. The wheelbase comes from the bike's geometry, or
  from a value the user enters for the test.
- **FR-9:** The system shall warn the user when road horizontal deviates from image horizontal by
  more than 1.0°. The warning shall say that measurements are already corrected to the axle line
  and that levelling the bike (e.g. with a front riser block) is still recommended.
- **FR-10:** The system shall compute saddle height, saddle setback, and saddle-to-bar reach and
  drop in mm from the clicked points, as defined above, relative to road horizontal.
- **FR-11:** The system shall scale body-landmark distances (KOPS offset) by
  (D − L) / D times the bike-plane scale, where:
  - D is the camera-to-bike-plane distance the user enters
  - L is the body-plane offset (configurable, default 120 mm)
  - Amended 2026-12-15: L is half the hip width in the rider profile (FR-1), or 120 mm when
    that is blank. Each point is placed by its own offset from the image centre: body
    landmarks at the body scale, bike points such as the BB at the bike-plane scale. Reason:
    scaling the knee-to-BB difference by one factor is off by the BB's distance from the
    image centre times L / D, about 12 mm when the BB sits 300 mm off-centre.

### Capture

- **FR-12:** The system shall show a live camera view with the filmed-side skeleton drawn over
  it, plus rolling knee, hip and torso angles.
  - Amended 2026-12-16: the live view, including the guided test's, also draws the six
    calibration points and the axle line of the bike's latest test over the feed, and names
    that test's date and camera distance, so the rider can put the camera back where it was by
    lining the bike up with them. Points are scaled from the size of the frame they were
    clicked on to the live frame; calibrations from before this change don't record that size
    and are drawn as clicked on a frame the live frame's size, which guided tests' are. The
    drawing is on the view only, never on calibration stills or recordings, and every test is
    still calibrated from its own clicks. Reason: between the rider's 2026-12-15 and
    2026-12-16 tests the camera moved, and knee angle at BDC read 4.4° lower at the same
    saddle height.
  - Amended 2026-12-16: the line-up comes from the bike's latest test whose frame has the live
    feed's shape (4:3); a test filmed in another shape, such as an imported 16:9 clip, is
    skipped. Reason: a 16:9 clip is a crop of the sensor by an amount that depends on the
    camera mode, so its points can't be placed on the 4:3 feed without guessing, and stretched
    points can't be lined up at all.
- **FR-13:** The system shall run a guided test sequence:
  1. calibration
  2. a warm-up timer (default 120 s)
  3. a capture that records automatically (default 45 s)

  Both durations shall be configurable.
  - FR-13.a: Before the warm-up starts, the system shall tell the rider to set the trainer to ERG
    mode at the standard test power, showing that wattage. It shall prefill the test power field
    with it.
  - Amended 2026-12-16: during the capture, the guided test also records where the rider sits
    and holds the bar, from the live tracker and the test's calibration: the hip's distance
    ahead of the saddle nose, and the wrist's distance ahead of and above the hood tip, along
    road horizontal and vertical, each the median over the capture. During a later guided
    test's warm-up on the same bike, it compares the last 3 s with the latest test that has
    them. It tells the rider to sit further forward or back when the hip is more than 10 mm
    off, and to move the hands when the wrist is more than 25 mm off; otherwise it says each
    matches. It never cues the torso or joint angles, which setup changes are meant to move.
    Distances use the bike-plane scale, so they're approximate, but they compare like with
    like: the same tracker, and a camera lined up as before (FR-12 amendment). Reason: two runs
    at one setup differed by 11.5 mm in KOPS and 22° at the elbow, because the rider sat
    further back and held the bar differently.
  - Amended 2026-12-16: the cues name their reference as the last guided test, since tests
    from imported clips have no position. A seat or hands position the reference has but the
    last 3 s lack is reported as not tracked yet, rather than left out. Reason: a missing line
    read as a match.
- **FR-14:** The system shall import a video file (MOV or MP4, H.264 or HEVC, up to 240 fps) as a
  test capture, and use the file's native frame rate.
  - Amended 2026-12-11: the native frame rate is the capture clock's rate: one tick is the median
    of the gaps between frame timestamps that are within 1.5× the shortest gap. Analysis times
    each frame by its own timestamp, never by frame index ÷ rate. Reason: iPhone slo-mo
    originals skip clock ticks; an indoor 240 fps iPhone 15 Pro clip had 30% of its frames
    missing, so its average rate read as 167 fps.
- **FR-15:** The system MAY watch a user-chosen folder and offer to import new video files that
  appear in it.

### Analysis

- **FR-16:** The system shall detect individual pedal strokes in a capture and compute the median
  cadence in rpm.
- **FR-17:** The system shall compute these per-stroke metrics:
  - knee angle at BDC and at TDC
  - hip angle at TDC (minimum)
  - torso angle (stroke mean)
  - shoulder angle (stroke mean)
  - elbow angle (stroke mean)
  - ankle angle at BDC
  - ankle range (maximum minus minimum over the stroke)
  - Amended 2026-12-13: ankle range is the maximum minus minimum of the ankle angle after a
    running median over 40 ms of capture time. Reason: frame-to-frame landmark jitter
    (median 0.7°, 95th percentile 2.5° at 240 fps on a real clip) inflated the raw range from
    about 28° to 30.6°, flipping the 20–30° preset verdict; the ranges' sources compare a
    filtered angle.
- **FR-18:** The system shall compute the KOPS offset at 3 o'clock, placing the pedal spindle at
  the BB centre plus the crank length horizontally forward.
  - Amended 2026-12-15: it is computed per stroke and summarized like the angles, in mm. A
    stroke whose knee is unsure at its 3 o'clock frame has no KOPS offset but is kept for the
    other metrics. A test without crank length or camera distance has no KOPS offset, and its
    report says which is missing. No shipped preset has a KOPS range yet, so it is reported
    without a classification until the rider adds one to a preset.
    - Amended 2026-12-15: when some strokes have no KOPS offset, the report says how many it
      covers, and calls its median low-confidence under 15 (FR-21). A camera distance no more
      than L also gives no KOPS offset, and the report asks for one above L in mm. Reason: a
      median from a few strokes read as one from every stroke, and a distance typed in cm put
      the knee behind the camera.
- **FR-19:** The system shall ignore landmark samples whose confidence is below a threshold
  (configurable, default 0.5). It shall drop a stroke when any landmark a metric needs is ignored
  in more than 10% of that stroke's frames.
  - Amended 2026-12-13: it shall also drop a stroke when the hip, knee or ankle is missing or
    ignored anywhere within a quarter stroke of either boundary (or that window runs past the
    clip), or when the foot is ignored at BDC. Each metric uses only frames where its own
    landmarks are confident. Reason: near BDC the ankle-to-hip distance is flat over many
    frames, so a boundary can land beside a gap that hides the real BDC; on a real clip this
    kept a partial revolution (79 rpm, knee angle 12° off). The threshold stays a fixed 0.5
    until the Settings screen exists.
- **FR-20:** The system shall report, for each metric:
  - the median and interquartile range over the usable strokes
  - a test quality score: usable strokes divided by detected strokes, as a percentage
- **FR-21:** The system shall flag a test as low-confidence when it has fewer than 15 usable
  strokes.
- **FR-22:** The system shall flag a test when its median cadence differs from the rider's target
  cadence by more than 5 rpm.
  - FR-22.a: The system shall flag a test when its test power differs from the rider's standard
    test power by more than 5 W.
  - FR-22.b: The system shall show a power-mismatch warning on any comparison (FR-26, FR-33)
    between two tests whose test powers differ by more than 5 W.
- **FR-23:** The system shall classify each metric as below, within or above the range in the
  bike's active preset.

### Targets

- **FR-24:** The system shall load target presets from YAML files in the app's data folder.
  - FR-24.a: The system shall ship three presets: road-endurance, road-aggressive and gravel.
  - FR-24.b: The system shall apply edited preset ranges the next time a report is generated,
    with no code change.

### Reporting and history

- **FR-25:** The system shall generate a self-contained HTML file for each test. It shall contain:
  - annotated frames at BDC, TDC and 3 o'clock
  - a metrics table (median, IQR, classification against targets)
  - the quality score and flags
  - the setup snapshot
  - the comparison with the previous test
  - Claude's recommendations
- **FR-26:** The system shall show, for any test that has a previous test of the same bike, the
  change in every metric median and every setup field since that test.
  - Amended 2026-12-15: the rider can also compare tests side by side. With 2 or 3 tests of one
    bike selected, View report opens a page with one column per test, oldest first: its date,
    setup and measured fields, each metric median against its target, and its BDC, TDC and
    3 o'clock pictures. Each column after the first shows its changes from the column to its
    left, with the power-mismatch warning (FR-22.b) when it applies. With one test selected,
    View report opens that test's report, compared with the previous test as before. More than
    3 can't be compared, since the pictures would no longer fit on screen. Reason: the rider
    wanted to see a few tests' positions next to each other, not only each test against the
    one before.
  - Amended 2026-12-16: when the bike's latest tests before this one have the same setup as it,
    the report also shows each metric's median combined over those tests and this one (the
    median of their medians), the range of their medians, and the combined median against its
    target, and says the changes since the previous test are run-to-run variation. Same setup
    means no field counted as changed under FR-27 and test power within 5 W, each earlier test
    compared with this one, so small moves can't add up across a run of tests. Reason: two runs
    at one setup differed by 5° at the knee, half a target range, so one test's median isn't
    enough to act on.
- **FR-27:** The system shall warn when more than one setup field changed since the previous test
  of the same bike.
  - Amended 2026-12-14: a measured field (saddle height, setback, reach, drop) counts as changed
    only when it moved more than 5 mm, shown to the whole mm; test power and notes don't count
    (power has its own warning, FR-22.b). Reason: clicks are good to 5 mm (NFR-4), so two
    clicks of an unchanged bike would otherwise read as a change.
- **FR-28:** The system shall chart each metric's median across all tests of a bike.
  - Amended 2026-12-15: each chart also shades the metric's target range from the bike's preset,
    so the rider can see whether changes move the median toward it. A metric without a range,
    or a preset that can't be read, is charted without one.

### Claude interpretation

- **FR-29:** The system shall produce a ranked list of recommendations with Claude, from the
  test's metrics, targets, setup, geometry and rider profile. Each item shall state:
  - the setup parameter
  - the direction
  - the amount (mm or degrees)
  - the reason
  - the metrics it addresses
  - Amended 2026-12-16: with same-setup tests (FR-26 amendment), Claude gets each metric's
    combined median, this test's median and the range of the tests' medians, and is told that
    differences inside that range are run-to-run variation. Reason: from one run it recommended
    lowering a saddle that the run before, at the same setup, had found in range.
- **FR-30:** The system shall mark exactly one recommendation as the next change.
- **FR-31:** The system shall compute, deterministically, the bar position that results from any
  stem length, stem angle and spacer stack, given the bike geometry.
  - FR-31.a: It shall display every component suggestion from Claude together with that computed
    bar position and its distance from the target position.
    - Amended 2026-12-14: the target comes from Claude's recommendations. When they move the bar,
      Claude states the bar move it wants from the current position and two or three stem and
      spacer combinations. Positions are measured from the top of the head tube, with the spacer
      stack taken to the stem's centreline and the stem angle measured square to the steerer.
      Without the head tube angle or the test's stem and spacers, positions are marked not
      computed. Decided by the rider.
- **FR-32:** The system shall compute, for a new frame's geometry, the saddle height, saddle
  setback, stem and spacer setup that reproduces the rider's current saddle and bar positions
  relative to the BB. It shall show how far the result is from those positions, with Claude's
  explanation of the trade-offs.
- **FR-33:** The system shall explain with Claude the differences between two tests the user
  picks. The explanation shall name every setup field that changed and every metric whose
  classification changed.
  - Amended 2026-12-14: a measured field counts as changed only when it moves more than 5 mm as
    shown, as in FR-27, because smaller moves are within click noise (NFR-4). Every typed field,
    test power and notes included, counts on any edit. Both tests' classifications use the bike's
    current preset, which the explanation names, so a preset edited since a test is applied to it.
- **FR-34:** The system shall complete and save a test's measurement report when Claude is
  unreachable or returns an error. It shall mark the Claude sections as unavailable and let the
  user regenerate them later.
- **FR-35:** The system shall record the model ID and the input and output token counts of every
  Claude call.

### Measurement guidance

**Guided measurements** are every value the rider measures or enters by hand:
- rider height and inseam
- stem length and stem angle
- spacer stack height
- crank length
- wheelbase, when entered by hand
- camera-to-bike-plane distance D
- standard and per-test power
- the tape-measure check of saddle height and setback (used to verify NFR-4)

- **FR-42:** The system shall provide a guide for every guided measurement, opened from a help
  control next to its input field. Each guide shall contain:
  - an illustration marking where the measurement starts and ends (or where to read it, e.g. the
    length printed inside the crank arm)
  - instructions of at most 120 words
  - the unit
  - the typical range
- **FR-43:** The system shall show, for each of the six calibration clicks (FR-7), an example
  illustration that highlights the point to click while that click is requested.
- **FR-44:** The system shall provide a camera-setup guide with illustrations covering:
  - camera distance and height (lens at about bottom-bracket-to-hip height)
  - camera aimed square to the bike
  - framing (both axles, the whole rider and the bar in view)
  - lighting
  - clothing (tight-fitting, contrasting with the background)

  It shall show the guide before the first test of each bike, and have it available from the
  test screen at any time.
- **FR-45:** The system SHOULD warn, and ask for confirmation, when a guided measurement is
  outside its typical range. Default ranges (configurable):

  | Measurement | Typical range |
  |---|---|
  | Rider height | 1400–2100 mm |
  | Inseam | 600–1000 mm |
  | Stem length | 60–150 mm |
  | Stem angle | −17° to +35° |
  | Spacer stack | 0–60 mm |
  | Crank length | 150–180 mm |
  | Wheelbase | 950–1250 mm |
  | Camera distance D | 2000–5000 mm |
  | Power | 50–500 W |

  - Amended 2026-12-14: spacer stack 15–80 mm. FR-31.a measures the stack to the stem's
    centreline, so a stem with no spacers already reads about 20 mm.
  - Amended 2026-12-15: Settings lists every guided measurement with a typical range, and the
    rider can change either end of a range or restore all the defaults. Changed ranges are kept
    in the local database. From then on, warnings and guides use them. Values already saved
    aren't asked about again.

- **FR-46:** The system MAY let the rider replace any guide illustration with their own photo,
  and restore the default.

### Persistence and settings

- **FR-36:** The system shall persist the profile, bikes, geometry, setups, tests, analyses and
  Claude outputs in a local SQLite database.
- **FR-37:** The system shall store each test's clip by default. The user shall be able to delete
  clips per test, or delete all clips older than a chosen age, and keep the test records.
  - Amended 2026-12-15: the user shall also be able to show a test's stored clip in Finder,
    since stored clips have generated names the rider can't match to a test.
- **FR-38:** The system shall re-analyze a test from its stored clip on request. It shall store
  the result as a new analysis version and keep earlier versions.
- **FR-39:** The system shall record, with each analysis, the tracker name, the pose-model version
  and the analysis settings that produced it.
- **FR-40:** The system shall store the Claude API key in the macOS Keychain. It shall fall back
  to the `ANTHROPIC_API_KEY` environment variable when the Keychain holds no key.
  - FR-40.a: The system shall never write the API key to the database, logs or reports.
- **FR-41:** The system shall read the Claude model ID from configuration, with
  `claude-opus-5-5` as the default.

## Non-Functional Requirements

- **NFR-1: Live latency.** The overlay shall render at 24 fps or more, with 200 ms or less from
  camera frame to overlay, for a 1080p live feed on an Apple Silicon M1 or newer.
  - Amended 2026-12-15: the live feed is 1920x1440 (4:3) at 60 fps, not 1080p. At 1x, the
    iPhone's widest view for apps, 16:9 couldn't fit the whole bike and rider in the rider's room,
    and 4:3 shows a third more height at the same width. The targets are unchanged.
- **NFR-2: Analysis time.** A report shall be ready within 3 minutes for a 45 s capture at 1080p
  60 fps, and within 12 minutes at 1080p 240 fps, on an M1 Pro or equivalent. Excluded: Claude
  response time.
  - Amended 2026-12-15: a guided capture is 1920x1440 at 60 fps (see NFR-1) and keeps the
    3-minute target. Imported clips keep the 1080p targets.
- **NFR-3: Repeatability.** Two back-to-back tests with no setup change shall produce medians that
  differ by at most:
  - 2° for knee angles
  - 3° for hip, torso, shoulder and elbow angles
- **NFR-4: Bike-measurement accuracy.** Saddle height and setback measured by clicks shall be
  within 5 mm of tape-measure values.
- **NFR-5: Scale.** One user, one process, one Mac. No concurrency requirements.
- **NFR-6: Availability.** Everything except the Claude features shall work fully offline.
- **NFR-7: Privacy.**
  - No frame or clip from a capture shall be sent to any external service.
  - Claude requests may contain only text, numbers, and geometry sources the user supplies.
- **NFR-8: Data retention.**
  - All data stays local until the user deletes it.
  - Clips stay until pruned (FR-37).
  - Analysis versions stay until the test is deleted.
- **NFR-9: Cost.** Claude spend per completed test, recommendations included, shall be at most
  US$0.50 at list price, judged by recorded token counts (FR-35).
- **NFR-10: Storage visibility.** The app shall show the total disk space its clips use.

## Interfaces

**GUI screens (PySide6)**
- Profile
- Bikes and Geometry, including Import with Claude
- Test: Calibrate → Warm-up → Capture, or Import clip
- Report
- History and Trends
- Fit Advisor: components and new frame
- Guides: measurement guides opened from help controls next to fields, illustrated calibration
  prompts, and the camera-setup guide
- Settings: API key, model ID, thresholds, durations, watched folder, clip pruning

**Developer CLI (SHOULD), for tuning on clips**
- `bikefit analyze <clip> [--bike <name>]`: run analysis on a clip and write the HTML report.
- `bikefit reanalyze <test-id>`: re-run a stored test.

**External systems**
- Anthropic Messages API (HTTPS) for geometry extraction, recommendations, suggestions and
  explanations.
- macOS Keychain.
- macOS camera devices (Continuity Camera).

**Data formats at the boundaries**

| Data | Format |
|---|---|
| Video in | MOV/MP4 (H.264, HEVC) |
| Targets | YAML presets |
| Guide illustrations | SVG (bundled); PNG/JPEG for the rider's own photos |
| Storage | SQLite database |
| Report | Self-contained HTML |
| Geometry and recommendation payloads | JSON matching fixed schemas (Claude structured outputs) |
| Data location | `~/Library/Application Support/BikeFit/` |

## Constraints

- **Platform:** macOS 14 or newer on Apple Silicon.
- **Runtime:** Python (see Technical Profile).
- **Libraries:**
  - PySide6 for the UI
  - OpenCV for video I/O
  - MediaPipe Pose Landmarker (light model live, heavy model for capture analysis)
  - SQLite
  - Anthropic Python SDK
  - `keyring`
- **Tracker abstraction:** body tracking shall sit behind a tracker interface, so a sticker
  tracker or RTMPose can be added without changing the analysis, reporting or storage code.
- **Guide illustrations:** original drawings bundled with the app and available offline. No
  manufacturer branding or copied product photos. Never generated at runtime.
- **Determinism:** every measurement and every geometry calculation is plain code. Given the same
  inputs and settings, re-running produces identical numbers.
- **Forbidden approaches:**
  - using Claude, or any model, to measure angles or positions from images of the rider
  - sending capture frames or clips off the machine
  - hard-coding fit-target ranges in source
  - sticker or marker tracking in v1

## Technical Profile

- **Language:** Python 3.12, or the newest version for which MediaPipe publishes macOS arm64
  wheels.
- **Runtime target:** a local desktop process on macOS arm64. A `.app` bundle is optional for v1.
- **Build and dependencies:** `uv` (lockfile committed).
- **Testing:** `pytest`. The analysis core is tested against synthetic landmark tracks and a
  small set of reference clips.

## Acceptance Criteria

### Profile, bikes and geometry
- **AC-1:** Given a fresh install, when the user saves a profile with every FR-1 field and
  restarts the app, then every value is shown unchanged.
- **AC-2:** Given two bikes saved with different filmed sides and presets, when the app restarts,
  then both bikes are listed with the correct side and preset.
- **AC-3:** Given a fixture set of three manufacturer geometry sources (one URL, one PDF, one
  image) and a chosen size, when each is imported, then stack, reach, seat and head tube angles,
  and wheelbase match the source table exactly.
- **AC-4:** Given a geometry image without wheelbase, when it is imported, then wheelbase is empty
  and flagged as missing.
- **AC-5:** Given extracted geometry, when the user cancels the review, then no geometry is saved.
  When the user edits a field and confirms, then the edited value is saved.
- **AC-6:** Given a previous test with stem length 100 mm, when a new test of the same bike is
  started, then the stem length field is prefilled with 100 mm.
  - Amended 2026-12-15: given a saved test with stem length 100 mm and notes "a", when its setup
    is corrected to 90 mm and "b", then the test has 90 mm and "b", no test is added, its report
    is unchanged, and a new test of that bike is prefilled with 90 mm.

### Calibration and bike measurements
- **AC-7:** Given axle clicks 1000 px apart and a wheelbase of 1000 mm, when calibration
  completes, then the scale is 1.000 mm/px (±0.1%).
  - Amended 2026-12-15: given the pointer over a frame pixel, then the magnifier's centre shows
    that pixel at 4 times its size. Given a click, when the right arrow is pressed twice, then
    that point is 2 frame pixels further right.
- **AC-8:** Given axle clicks whose connecting line is tilted 2.0° from image horizontal, then a
  level warning is shown, saying measurements are corrected to the axle line. Given 0.5°, no
  warning is shown.
- **AC-8.a:** Given a synthetic calibration frame and landmark track, and the same scene rotated
  by 2.0° in the image, then saddle setback, reach, drop and torso angle from the two agree within
  0.5 mm and 0.5°.
- **AC-9:** Given a synthetic calibration frame with known point coordinates, then saddle height,
  setback, reach and drop equal the values computed by hand within 0.5 mm.
- **AC-10:** Given the rider's bike, when calibrated on a real capture, then saddle height and
  setback are within 5 mm of tape-measure values.
  - Amended 2026-12-16: given a test clicked at the top of the hood and the next at the hood
    tip 40 mm further forward, then the comparison shows reach as not comparable and no
    setup change is counted for it.
- **AC-11:** Given D = 3000 mm and L = 120 mm, then the body scale equals 0.96 × the bike-plane
  scale.
  - Amended 2026-12-15: given a hip width of 300 mm, then L = 150 mm and, at D = 3000 mm, the
    body scale is 0.950 × the bike-plane scale. Given no hip width, L = 120 mm.

### Capture
- **AC-12:** Given a connected Continuity Camera at 1080p, when live view runs for 60 s, then the
  filmed-side skeleton and rolling angles are drawn on every displayed frame. The measured display
  rate and latency meet NFR-1.
  - Amended 2026-12-15: the feed is 1920x1440 at 60 fps (see NFR-1).
  - Amended 2026-12-16: given a bike whose latest test clicked its BB at (1000, 800) on a
    1920x1440 frame, then a 960x720 live frame shows a line-up point at (500, 400) and names
    that test's camera distance. Given a bike without tests, then no line-up is drawn.
- **AC-13:** Given the default durations, when the guided sequence runs, then capture starts
  after 120 s of warm-up, stops on its own at 45 s, and the clip is saved. Given durations of
  60 s and 30 s, then the sequence uses them.
  - Amended 2026-12-16: given a latest test with the hip 30 mm behind the saddle nose, when the
    warm-up's last 3 s have it 45 mm behind, then the warm-up says to sit about 15 mm further
    forward. Given the wrist within 25 mm of that test's, then it says the hands match.
- **AC-13.a:** Given a standard test power of 180 W, when the guided sequence starts, then an ERG
  instruction showing 180 W appears before the warm-up and the test power field is prefilled with
  180 W.
- **AC-14:** Given an iPhone 240 fps HEVC MOV, when it is imported, then the import succeeds and
  the analysis frame rate is 240.
  - Amended 2026-12-11: given an iPhone 240 fps HEVC MOV original in which the camera skipped
    frames, when it is imported, then the analysis frame rate is 240, each frame keeps its own
    timestamp, and the report shows how many frames were dropped. Reason: see FR-14.
- **AC-15:** Given a watched folder is set, when a MOV file is copied into it, then an import
  prompt appears within 10 s.

### Analysis
- **AC-16:** Given a synthetic landmark track of 40 strokes at 90 rpm, when analyzed, then exactly
  40 strokes are detected and the median cadence is 90 ± 1 rpm.
- **AC-17:** Given a synthetic landmark track with known joint positions, when analyzed, then every
  FR-17 metric equals its hand-computed value within 0.5°.
- **AC-18:** Given a BB position, crank length 172.5 mm, a known scale, and a knee landmark 20 mm
  ahead of the spindle at 3 o'clock, then the KOPS offset is +20 ± 1 mm.
  - Amended 2026-12-15: the BB sits off the image centre in this fixture, so a single scale on
    the knee-to-BB difference fails it. Given no camera distance, the report says the KOPS
    offset needs one.
- **AC-19:** Given a track where knee confidence is below 0.5 in 15% of stroke 7's frames, then
  stroke 7 is dropped. At 5%, it is kept.
- **AC-20:** Given 30 detected strokes of which 6 are dropped, then the quality score is 80% and
  medians and IQRs are computed over 24 strokes.
- **AC-21:** Given 14 usable strokes, then the test is flagged low-confidence. Given 15, it is not.
- **AC-22:** Given a target cadence of 90 rpm, a median of 84 rpm is flagged and a median of
  86 rpm is not.
- **AC-22.a:** Given a standard test power of 180 W, a test at 190 W is flagged and a test at
  184 W is not.
- **AC-22.b:** Given two tests at 180 W and 200 W, then their comparison and their Claude
  explanation both carry a power-mismatch warning. Given 180 W and 183 W, neither does.
- **AC-23:** Given a preset knee-angle-at-BDC range of 145–155°, then 143° is classified below,
  150° within and 157° above.

### Targets
- **AC-24:** Given a fresh install, then the three FR-24.a presets exist. When the knee range in
  one is edited and an existing test's report is regenerated, then the new classification appears
  with no code change.

### Reporting and history
- **AC-25:** Given a completed test, when its HTML report is opened with networking disabled, then
  every FR-25 section renders from that single file.
- **AC-26:** Given two consecutive tests where saddle height rose 6 mm, then the comparison shows
  +6 mm on saddle height and the change in every metric median.
  - Amended 2026-12-15: given 3 selected tests where saddle height rose 6 mm each time, then the
    side-by-side page has 3 columns oldest first, the second and third each showing +6 mm on
    saddle height, and each column has its BDC, TDC and 3 o'clock pictures. Given 4 selected
    tests, View report is unavailable and says at most 3 can be compared.
  - Amended 2026-12-16: given a test whose two previous tests have the same setup and knee
    angles at BDC of 149°, 154° and 151°, then its report shows a combined median of 151.0°,
    a range of 149.0 to 154.0° and calls the change since the previous test run-to-run
    variation. Given a saddle 6 mm lower than the previous test's, then no combined medians
    are shown.
- **AC-27:** Given two setup fields changed since the previous test, then a multiple-change warning
  is shown. Given one changed field, no warning is shown.
- **AC-28:** Given a bike with 5 tests, then each metric's trend chart has 5 points in test order.
  - Amended 2026-12-15: given a preset range of 140 to 150° for knee angle at BDC, then that
    chart shades 140 to 150° and names the range.

### Claude interpretation
- **AC-29:** Given a fixture test, when recommendations are generated, then the output validates
  against the recommendation schema. Every item has parameter, direction, amount, reason and
  metric references, and exactly one item is marked next change.
- **AC-30:** Given head tube angle 73°, stem 90 mm at −6°, and 20 mm of spacers, then the computed
  bar position matches a hand calculation within 1 mm. Every component suggestion shown includes
  its computed position and its distance from the target.
- **AC-31:** Given current saddle and bar positions and a new frame's geometry, then the computed
  setup, put back through the solver, reproduces the current positions within 2 mm, or reports the
  remaining distance.
- **AC-32:** Given two tests that differ in saddle height and in the classification of knee angle
  at BDC, then the explanation names saddle height and knee angle at BDC.
- **AC-33:** Given networking is disabled, when a test completes, then the report is saved with
  Claude sections marked unavailable. When networking is restored and the user regenerates, then
  those sections are filled.
- **AC-34:** Given any Claude call, then a record exists with the model ID and input and output
  token counts.

### Measurement guidance
- **AC-45:** Given the list of guided measurements, then every one has a help control. Each opens
  a guide with an illustration file that exists, instructions of 120 words or fewer, a unit and a
  typical range. This is checked automatically over the field registry.
- **AC-46:** Given calibration in progress, then for each of the six clicks the matching example
  illustration is shown with that point highlighted, 6 out of 6.
- **AC-47:** Given a bike with no tests, when its first test starts, then the camera-setup guide is
  shown before calibration. Given a bike with tests, the guide doesn't appear on its own but opens
  from the test screen.
- **AC-48:** Given stem length 300 mm is entered, then an out-of-range warning asks for
  confirmation, and confirming saves 300 mm. Given 100 mm, no warning is shown.
  - Amended 2026-12-15: given the stem-length range changed in Settings to 60–320 mm, then
    300 mm saves without a warning, and the stem-length guide shows 60 to 320 mm, also after a
    restart. After restoring the defaults, 300 mm is warned about again.
- **AC-49:** Given the rider swaps the stem-length illustration for their own photo, then the
  guide shows the photo. After a reset, it shows the bundled illustration again.

### Persistence and settings
- **AC-35:** Given a test whose clip is deleted, then the test and its report stay viewable and
  re-analysis is disabled. Pruning clips older than 30 days removes only those clips.
  - Amended 2026-12-15: given a test with a stored clip, then Finder can be asked to show that
    clip's file; given a test whose clip is deleted, it can't.
- **AC-36:** Given a test with a stored clip, when it is re-analyzed, then a second analysis
  version exists alongside the first. Each records tracker name, model version and settings.
- **AC-37:** Given an API key entered in Settings, then it exists in the Keychain, and a search of
  the database, logs and reports for the key finds nothing. Given an empty Keychain and
  `ANTHROPIC_API_KEY` set, then Claude calls succeed.
- **AC-38:** Given the configured model ID is changed, then the next Claude call records the new
  ID.

### Non-functional
- **AC-39:** Given two back-to-back 45 s tests with no setup change, then the medians differ within
  the NFR-3 limits.
- **AC-40:** Given 45 s reference clips at 60 fps and 240 fps, then their reports are ready within
  the NFR-2 limits on the reference Mac.
- **AC-41:** Given outbound-request logging is on for a full test with recommendations, then no
  request contains a capture frame or clip, and all requests go only to the Anthropic API.
- **AC-42:** Given 10 completed tests, then the recorded token counts at list price give at most
  US$0.50 per test.
- **AC-43:** Given stored clips, then Settings shows their total size within 1% of the size on
  disk.
- **AC-44:** Given networking is disabled, then calibration, capture, analysis, reports, history,
  solver calculations and every guide illustration all work without error.

### Coverage

| FR / NFR | Verified by |
|---|---|
| FR-1 | AC-1 |
| FR-2 | AC-2 |
| FR-3 | AC-3 |
| FR-3.a | AC-4 |
| FR-3.b | AC-5 |
| FR-4 | AC-5 |
| FR-5 | AC-6, AC-13.a, AC-26 |
| FR-6 | AC-6 |
| FR-7 | AC-7, AC-9 |
| FR-8 | AC-7 |
| FR-9 | AC-8 |
| FR-10 | AC-8.a, AC-9, AC-10 |
| FR-11 | AC-11 |
| FR-12 | AC-12 |
| FR-13 | AC-13 |
| FR-13.a | AC-13.a |
| FR-14 | AC-14 |
| FR-15 | AC-15 |
| FR-16 | AC-16 |
| FR-17 | AC-17, AC-8.a (torso angle against road horizontal) |
| FR-18 | AC-18 |
| FR-19 | AC-19 |
| FR-20 | AC-20 |
| FR-21 | AC-21 |
| FR-22 | AC-22 |
| FR-22.a | AC-22.a |
| FR-22.b | AC-22.b |
| FR-23 | AC-23 |
| FR-24, FR-24.a, FR-24.b | AC-24 |
| FR-25 | AC-25 |
| FR-26 | AC-26 |
| FR-27 | AC-27 |
| FR-28 | AC-28 |
| FR-29 | AC-29 |
| FR-30 | AC-29 |
| FR-31, FR-31.a | AC-30 |
| FR-32 | AC-31 |
| FR-33 | AC-32 |
| FR-34 | AC-33 |
| FR-35 | AC-34, AC-42 |
| FR-42 | AC-45, AC-44 |
| FR-43 | AC-46 |
| FR-44 | AC-47 |
| FR-45 | AC-48 |
| FR-46 | AC-49 |
| FR-36 | AC-1, AC-2 |
| FR-37 | AC-35 |
| FR-38 | AC-36 |
| FR-39 | AC-36 |
| FR-40, FR-40.a | AC-37 |
| FR-41 | AC-38 |
| NFR-1 | AC-12 |
| NFR-2 | AC-40 |
| NFR-3 | AC-39 |
| NFR-4 | AC-10 |
| NFR-6 | AC-44 |
| NFR-7 | AC-41 |
| NFR-8 | AC-35 |
| NFR-9 | AC-42 |
| NFR-10 | AC-43 |

NFR-5 (scale) is a statement of scope and has no test.

## Open Questions

1. **Body-plane offset L.** Is a fixed 120 mm default good enough, or should it come from the
   rider profile (e.g. half the hip width)? It affects only the KOPS offset.
   - Amended 2026-12-15: answered: half the hip width from the profile, 120 mm when it's
     blank (FR-1, FR-11).
2. **Analysis throughput.** Can MediaPipe's heavy model meet NFR-2 at 240 fps on your Mac? If not,
   is analyzing every second frame of a 240 fps clip acceptable?
   - Amended 2026-12-13: answered: yes. Analyze every frame with the heavy model on the CPU
     delegate; no frame skipping. On a 45 s window of a real 1080p 240 fps iPhone clip (M5 Pro),
     heavy took 11.7 ms per frame, so a full 10,800-frame capture needs about 132 s of the
     12-minute NFR-2 budget. The GPU delegate was no faster for heavy and slower for lite.
     Method: `spikes/pose_throughput.py`.
3. **Ground truth for repeatability.** NFR-3 measures consistency, not absolute accuracy. Do you
   also want an absolute check (e.g. goniometer readings at a held static pose), and with what
   tolerance?
4. **Continuity Camera control.** Can OpenCV select the iPhone feed at 1080p 60 fps and avoid slow
   auto-exposure? If not, is a small AVFoundation capture helper acceptable within the Python
   constraint?
   - Amended 2026-12-14: answered: no for OpenCV, yes for a helper. OpenCV's AVFoundation
     backend gives the iPhone feed at 1080p 30 fps only, picks cameras by an index that doesn't
     follow macOS's order, and exposes no exposure control. A PyObjC AVFoundation helper (the
     rider approved PyObjC as a dependency) picks the iPhone by its Continuity flag and, holding
     the device's configuration lock across session start, held 1080p 60 fps wirelessly for
     49 s with no gaps. macOS offers no exposure modes for the iPhone and attaches no exposure
     time to frames, so shutter speed can't be set or read; brightness stayed within 1.5 levels
     over the ride, with no hunting. A 48 s ride analysed with 54 of 55 strokes usable. 2 of 6
     sessions started at 30 fps, so capture must check the delivered rate and restart.
     Method: `spikes/avfoundation_probe.py`, `spikes/continuity_probe.py`.
   - Amended 2026-12-15: the helper takes the iPhone's 1920x1440 (4:3) 60 fps format instead of
     1920x1080. Apps get 1x as the widest zoom (the ultra-wide lens comes only with Center Stage,
     which must stay off), and 16:9 couldn't fit the whole bike and rider in the rider's room.
5. **Preset contents.** Which sources set the starting ranges for the three presets (e.g. Holmes
   25–35° knee flexion at BDC, which is 145–155° interior)? Or will you supply your own?
   - Amended 2026-12-13: answered: ship the researched ranges in `docs/preset-ranges.md`. They
     come from dynamic 2D studies where available: dynamic knee flexion at BDC reads about 8°
     more than static, so Holmes' static 145–155° is not used. Each range is labelled sourced,
     partly sourced or a reasoned default; gravel has no published angle data, so its
     adjustments are reasoned defaults.
6. **Saddle height definition.** Is a straight line from BB to the clicked saddle top acceptable,
   or must it be measured along the seat tube axis (which needs one more click)?
   - Amended 2026-12-14: answered: the straight line from BB centre to the clicked saddle top,
     as the glossary defines it; no seat-tube click.
7. **Geometry sources.** May Claude fetch only the URL you provide, or also search geometry
   databases when a field is missing (FR-3.a currently says: leave it empty)?
8. **Illustration style and source.** Simple line drawings of a generic road bike, drawn as part
   of the build, are assumed. Would you rather photograph your own bike for some guides (FR-46
   allows replacing them later), and should gravel-specific drawings exist for flared bars?
   - Amended 2026-12-14: answered: simple line drawings of a generic bike, drawn as part of the
     build, are fine; the rider can swap in their own photos later (FR-46). No gravel-specific
     flared-bar drawings for v1: one generic drawing serves every guide.
