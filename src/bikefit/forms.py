import re

from bikefit.errors import FormError

# "1.067" is 1067 in a pt-BR table but 1.067 elsewhere; no bike measurement needs 3 decimals.
THOUSANDS = re.compile(r"\d{1,3}([.,]\d{3})+")


def parse_number(text: str, label: str) -> float | None:
    """A typed measurement, None when left empty; a decimal comma is accepted, as many
    geometry tables use one."""
    if not (text := text.strip()):
        return None
    if THOUSANDS.fullmatch(text):
        raise FormError(
            f"{label}: write {text.replace(',', '').replace('.', '')}"
            f" without a thousands separator, not {text!r}"
        )
    try:
        return float(text.replace(",", "."))
    except ValueError as err:
        raise FormError(f"{label} must be a number, not {text!r}") from err
