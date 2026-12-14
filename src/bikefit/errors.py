class BikefitError(Exception):
    """Base for errors the user can act on."""


class ClipError(BikefitError):
    """A video clip can't be opened or decoded."""


class CalibrationError(BikefitError):
    """Calibration clicks or a saved calibration are unusable."""


class ProfileError(BikefitError):
    """A rider profile value is missing or impossible."""


class StorageError(BikefitError):
    """The local database can't be used."""
