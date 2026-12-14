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


class PresetError(BikefitError):
    """A target preset is missing or its file can't be used."""


class BikeError(BikefitError):
    """A bike or its geometry is incomplete or out of range."""
