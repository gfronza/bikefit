class BikefitError(Exception):
    """Base for errors the user can act on."""


class ClipError(BikefitError):
    """A video clip can't be opened or decoded."""


class CalibrationError(BikefitError):
    """Calibration clicks or a saved calibration are unusable."""
