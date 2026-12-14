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


class SetupError(BikefitError):
    """A test's setup snapshot is incomplete or out of range."""


class FormError(BikefitError):
    """A typed value can't be read as what its field needs."""


class ClaudeError(BikefitError):
    """A Claude call that couldn't be made or was refused."""


class CameraError(BikefitError):
    """The live camera can't be found, opened or kept at the needed format."""
