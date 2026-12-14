"""OQ-4 spike: the Continuity Camera through a small AVFoundation helper (PyObjC).

Usage: uv run --with pyobjc-framework-AVFoundation --with pyobjc-framework-CoreMedia \\
       --with pyobjc-framework-Quartz --with pyobjc-framework-libdispatch \\
       python spikes/avfoundation_probe.py [--seconds S] [--fps N]

Picks the iPhone by its Continuity flag, sets 1920x1080 at the asked frame rate, turns the
video effects off, and reads frames for a while. It prints what was delivered: frame timing
from the camera's own timestamps, drops AVFoundation reports, the exposure time attached to
each frame, brightness drift and a sharpness score of the moving parts. No frame is kept or
shown: capture frames never leave the machine.
"""

import argparse
import itertools
import statistics
import threading
from typing import Any

import AVFoundation as AVF  # type: ignore[import-not-found,unused-ignore]  # PyObjC: spike-only
import CoreMedia as CM  # type: ignore[import-not-found,unused-ignore]
import cv2
import libdispatch  # type: ignore[import-not-found,unused-ignore]
import numpy as np
import objc  # type: ignore[import-not-found,unused-ignore]
import Quartz  # type: ignore[import-not-found,unused-ignore]


class Stats:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.stamps: list[float] = []
        self.exposures: list[float] = []
        self.isos: list[float] = []
        self.brightness: list[float] = []
        self.motion_sharpness: list[float] = []
        self.drops = 0
        self.sizes: set[tuple[int, int]] = set()
        self.previous: np.ndarray | None = None


STATS = Stats()


class Delegate(AVF.NSObject):  # type: ignore[misc]  # PyObjC classes are untyped
    def captureOutput_didOutputSampleBuffer_fromConnection_(
        self, output: Any, buffer: Any, connection: Any
    ) -> None:
        stamp = CM.CMTimeGetSeconds(CM.CMSampleBufferGetPresentationTimeStamp(buffer))
        exif = CM.CMGetAttachment(buffer, Quartz.kCGImagePropertyExifDictionary, None)[0]
        pixels = CM.CMSampleBufferGetImageBuffer(buffer)
        Quartz.CVPixelBufferLockBaseAddress(pixels, Quartz.kCVPixelBufferLock_ReadOnly)
        try:
            width = Quartz.CVPixelBufferGetWidth(pixels)
            height = Quartz.CVPixelBufferGetHeight(pixels)
            row = Quartz.CVPixelBufferGetBytesPerRow(pixels)
            base = Quartz.CVPixelBufferGetBaseAddress(pixels)
            raw = np.frombuffer(base.as_buffer(row * height), dtype=np.uint8)
            bgra = raw.reshape(height, row // 4, 4)[:, :width]
            # Quarter size keeps the callback well inside a 16.7 ms frame.
            grey = cv2.cvtColor(bgra[::4, ::4], cv2.COLOR_BGRA2GRAY)
        finally:
            Quartz.CVPixelBufferUnlockBaseAddress(pixels, Quartz.kCVPixelBufferLock_ReadOnly)
        with STATS.lock:
            STATS.stamps.append(stamp)
            STATS.sizes.add((width, height))
            STATS.brightness.append(float(grey.mean()))
            if exif is not None:
                if (exposure := exif.get("ExposureTime")) is not None:
                    STATS.exposures.append(float(exposure))
                if isos := exif.get("ISOSpeedRatings"):
                    STATS.isos.append(float(isos[0]))
            if STATS.previous is not None:
                moving = cv2.absdiff(grey, STATS.previous) > 25
                if moving.mean() > 0.002:
                    edges = np.abs(cv2.Laplacian(grey, cv2.CV_64F))
                    STATS.motion_sharpness.append(float(edges[moving].mean()))
            STATS.previous = grey

    def captureOutput_didDropSampleBuffer_fromConnection_(
        self, output: Any, buffer: Any, connection: Any
    ) -> None:
        with STATS.lock:
            STATS.drops += 1


FINISHED = threading.Event()


def pump(seconds: float) -> None:
    """Sleep while running the main run loop, which delivers the recording callbacks."""
    until = AVF.NSDate.dateWithTimeIntervalSinceNow_(seconds)
    AVF.NSRunLoop.currentRunLoop().runUntilDate_(until)


class Recorder(AVF.NSObject):  # type: ignore[misc]  # PyObjC classes are untyped
    def captureOutput_didFinishRecordingToOutputFileAtURL_fromConnections_error_(
        self, output: Any, url: Any, connections: Any, error: Any
    ) -> None:
        print("recording finished:", url.path(), "error:", error)
        FINISHED.set()


def iphone() -> Any:
    session = (
        AVF.AVCaptureDeviceDiscoverySession.discoverySessionWithDeviceTypes_mediaType_position_(
            [AVF.AVCaptureDeviceTypeContinuityCamera, AVF.AVCaptureDeviceTypeExternal],
            AVF.AVMediaTypeVideo,
            AVF.AVCaptureDevicePositionUnspecified,
        )
    )
    for device in session.devices():
        if device.isContinuityCamera():
            return device
    raise SystemExit("no Continuity Camera: lock the iPhone, keep it still and near the Mac")


def configure(device: Any, fps: int) -> None:
    chosen = None
    for candidate in device.formats():
        size = CM.CMVideoFormatDescriptionGetDimensions(candidate.formatDescription())
        rates = [r.maxFrameRate() for r in candidate.videoSupportedFrameRateRanges()]
        if (size.width, size.height) == (1920, 1080) and max(rates) >= fps:
            chosen = candidate
    if chosen is None:
        raise SystemExit(f"no 1920x1080 format at {fps} fps")
    ok, error = device.lockForConfiguration_(None)
    if not ok:
        raise SystemExit(f"can't configure the camera: {error}")
    device.setActiveFormat_(chosen)
    duration = CM.CMTimeMake(1, fps)
    device.setActiveVideoMinFrameDuration_(duration)
    device.setActiveVideoMaxFrameDuration_(duration)
    modes = {0: "locked", 1: "auto", 2: "continuous", 3: "custom"}
    print(
        "exposure modes supported:",
        [n for m, n in modes.items() if device.isExposureModeSupported_(m)],
    )
    print("exposure mode now:", modes.get(device.exposureMode()))


def effects_off() -> None:
    # Center Stage crops and follows the rider, which would change the calibration's scale.
    AVF.AVCaptureDevice.setCenterStageControlMode_(AVF.AVCaptureCenterStageControlModeApp)
    AVF.AVCaptureDevice.setCenterStageEnabled_(False)


def report_effects(device: Any) -> None:
    for name in (
        "isCenterStageActive",
        "isPortraitEffectActive",
        "isStudioLightActive",
        "reactionEffectsEnabled",
        "isBackgroundReplacementActive",
    ):
        method = getattr(device, name, None)
        print(f"  {name}: {'n/a' if method is None else method()}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=30.0)
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--record", help="also record the feed to this .mov file (stays local)")
    args = parser.parse_args()

    device = iphone()
    print("camera:", device.modelID(), device.deviceType())
    effects_off()
    session = AVF.AVCaptureSession.alloc().init()
    camera_input, error = AVF.AVCaptureDeviceInput.deviceInputWithDevice_error_(device, None)
    if camera_input is None:
        raise SystemExit(f"can't open the camera: {error}")
    session.addInput_(camera_input)
    output = AVF.AVCaptureVideoDataOutput.alloc().init()
    output.setVideoSettings_(
        {Quartz.kCVPixelBufferPixelFormatTypeKey: Quartz.kCVPixelFormatType_32BGRA}
    )
    output.setAlwaysDiscardsLateVideoFrames_(True)
    delegate = Delegate.alloc().init()
    queue = libdispatch.dispatch_queue_create(b"bikefit.capture", None)
    output.setSampleBufferDelegate_queue_(delegate, queue)
    session.addOutput_(output)
    movie = AVF.AVCaptureMovieFileOutput.alloc().init()
    if args.record:
        session.addOutput_(movie)
    # The lock must outlast startRunning, or the session resets the format to its preset.
    configure(device, args.fps)
    session.startRunning()
    device.unlockForConfiguration()
    rates = [r.maxFrameRate() for r in device.activeFormat().videoSupportedFrameRateRanges()]
    print(
        "active format max rate:",
        max(rates),
        "frame duration:",
        CM.CMTimeGetSeconds(device.activeVideoMinFrameDuration()),
    )
    recorder = Recorder.alloc().init()
    if args.record:
        url = AVF.NSURL.fileURLWithPath_(args.record)
        movie.startRecordingToOutputFileURL_recordingDelegate_(url, recorder)
    print("effects while running:")
    report_effects(device)
    for second in range(int(min(args.seconds, 600))):
        pump(1)
        with STATS.lock:
            count, light = len(STATS.stamps), STATS.brightness[-1] if STATS.brightness else None
        print(
            f"  t={second + 1}s frames={count} brightness={light} running={session.isRunning()} "
            f"connected={device.isConnected()} suspended={device.isSuspended()}"
        )
    if args.record:
        movie.stopRecording()
        for _ in range(300):  # up to 30 s to write the file's index
            if FINISHED.is_set():
                break
            pump(0.1)
        else:
            print("recording didn't finish")
    session.stopRunning()
    print("active frame duration:", CM.CMTimeGetSeconds(device.activeVideoMinFrameDuration()))
    report(args.fps)


def report(fps: int) -> None:
    with STATS.lock:
        stamps, exposures, isos = STATS.stamps[:], STATS.exposures[:], STATS.isos[:]
        brightness, sharpness = STATS.brightness[:], STATS.motion_sharpness[:]
        drops, sizes = STATS.drops, STATS.sizes
    if len(stamps) < 3:
        raise SystemExit("too few frames to measure")
    start = next(i for i, t in enumerate(stamps) if t - stamps[0] >= 1.0)
    steady = stamps[start:]
    intervals_ms = sorted(1000 * (b - a) for a, b in itertools.pairwise(steady))
    nominal_ms = 1000 / fps
    gaps = [i for i in intervals_ms if i > 1.5 * nominal_ms]
    print(f"sizes delivered: {sorted(sizes)}")
    print(f"frames: {len(stamps)} in {stamps[-1] - stamps[0]:.1f} s (camera clock)")
    print(f"steady rate: {(len(steady) - 1) / (steady[-1] - steady[0]):.2f} fps")
    print(
        f"interval ms: median {statistics.median(intervals_ms):.2f}, "
        f"p99 {intervals_ms[int(0.99 * (len(intervals_ms) - 1))]:.2f}, max {intervals_ms[-1]:.2f}"
    )
    missing = sum(round(i / nominal_ms) - 1 for i in gaps)
    print(
        f"gaps over 1.5 frames: {len(gaps)}, about {missing} frames missing; drops reported {drops}"
    )
    if exposures:
        shutters = sorted({round(1 / e) for e in exposures if e > 0})
        print(f"exposure: median 1/{round(1 / statistics.median(exposures))} s, seen 1/{shutters}")
    else:
        print("exposure: not attached to frames")
    if isos:
        print(f"ISO: median {statistics.median(isos):.0f}, range {min(isos):.0f}-{max(isos):.0f}")
    seconds = [brightness[i : i + fps] for i in range(0, len(brightness), fps)]
    print(f"brightness per ~second: {[round(statistics.fmean(c), 1) for c in seconds if c]}")
    if sharpness:
        print(f"moving-edge sharpness (quarter size): median {statistics.median(sharpness):.1f}")


if __name__ == "__main__":
    objc.options.verbose = True
    main()
