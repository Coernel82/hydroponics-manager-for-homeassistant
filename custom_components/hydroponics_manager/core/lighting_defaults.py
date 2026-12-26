"""Parameters of the daylight DLI estimate and the lamp fill plan (module E). Pure data, no Home Assistant imports.

Two kinds of numbers live here, and every value carries its provenance:

* ``SOURCED``: plant and physics facts taken from a source (title, URL, evidence mark).
* ``DEVELOPER_DEFAULT``: behaviour thresholds chosen by the developer, not facts.

Every value can be replaced by the user: ``LightingParameters(overrides)`` takes the stored overrides (key -> number);
an override wins and is labelled ``USER`` in the provenance. The glazing PAR transmission is deliberately NOT here:
no value is preset, it comes from the greenhouse glazing or from the user.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from .texts import note

__all__ = [
    "DEVELOPER_DEFAULT",
    "PARAMETERS",
    "SOURCED",
    "USER",
    "AppliedRule",
    "LightingParameters",
    "Parameter",
]

SOURCED = "sourced"
DEVELOPER_DEFAULT = "developer default"
USER = "user override"

_BIGLEAF = "https://search.r-project.org/CRAN/refmans/bigleaf/html/Rg.to.PPFD.html"
_APOGEE = "https://www.apogeeinstruments.com/conversion-ppfd-to-lux/"


@dataclass(frozen=True, slots=True)
class Parameter:
    """One changeable number with its unit, valid range and provenance."""

    key: str
    default: float
    unit: str
    kind: str  # SOURCED or DEVELOPER_DEFAULT
    minimum: float  # exclusive lower bound of a plausible value
    maximum: float  # inclusive upper bound
    source: str = ""  # title and URL for sourced values, the reason for developer defaults
    evidence: str = ""  # read_original / search_summary for sourced values
    note: str = ""

    def provenance(self) -> str:
        """Return a one-line provenance text."""
        if self.kind == SOURCED:
            return f"sourced ({self.evidence}): {self.source}"
        return f"developer default: {self.source}"


PARAMETERS: dict[str, Parameter] = {
    p.key: p
    for p in (
        Parameter(
            "par_fraction_of_global", 0.5, "W/W", SOURCED, 0.0, 1.0,
            f"bigleaf Rg.to.PPFD, frac_PAR default, {_BIGLEAF}", "read_original",
            "Measured means are lower (0.45-0.49 in other studies, search summaries); the user may set 0.45-0.50.",
        ),
        Parameter(
            "umol_per_j_par", 4.6, "umol/J", SOURCED, 0.0, 10.0,
            f"bigleaf Rg.to.PPFD, J_to_mol, {_BIGLEAF}", "read_original",
            "McCree 1972 gives 4.57 (below 1 percent difference).",
        ),
        Parameter(
            "lux_to_ppfd_sunlight", 0.0185, "umol/m2/s per lux", SOURCED, 0.0, 1.0,
            f"Apogee Instruments, Conversion - PPFD to Lux, sunlight row, {_APOGEE}", "read_original",
            "Valid for daylight only; lamp light needs another factor and lux is unreliable for grow LEDs.",
        ),
        Parameter(
            "max_hold_minutes", 30.0, "min", DEVELOPER_DEFAULT, 0.0, 1440.0,
            "a positive light reading older than this is not assumed to still hold; the time counts as a data gap",
        ),
        Parameter(
            "min_sensor_coverage", 0.8, "fraction", DEVELOPER_DEFAULT, 0.0, 1.0,
            "below this share of covered daylight time a sensor series is replaced by the irradiance estimate if one is possible",
        ),
    )
}


@dataclass(frozen=True, slots=True)
class AppliedRule:
    """One rule or parameter that took part in a result: value, threshold and where it comes from."""

    key: str
    value: float | str | None
    threshold: float | str | None
    unit: str
    provenance: str


class LightingParameters:
    """Resolved parameters: defaults from ``PARAMETERS`` plus stored user overrides."""

    def __init__(self, overrides: Mapping[str, float] | None = None) -> None:
        """Check the overrides; ``problem`` names the first invalid one (unknown key or out of range)."""
        self._overrides: dict[str, float] = {}
        self.problem: str | None = None
        for key, value in (overrides or {}).items():
            spec = PARAMETERS.get(key)
            if spec is None:
                self.problem = self.problem or note("lighting.unknown_lighting_parameter", key=key)
            elif not isinstance(value, (int, float)) or not spec.minimum < value <= spec.maximum:
                self.problem = self.problem or note(
                    "lighting.override_outside_range", key=key, value=repr(value), minimum=spec.minimum, maximum=spec.maximum
                )
            else:
                self._overrides[key] = float(value)

    def value(self, key: str) -> float:
        """Return the effective value of ``key``."""
        return self._overrides.get(key, PARAMETERS[key].default)

    def provenance(self, key: str) -> str:
        """Return the provenance of the effective value."""
        if key in self._overrides:
            return f"{USER} (default {PARAMETERS[key].default:g} {PARAMETERS[key].unit}: {PARAMETERS[key].provenance()})"
        return PARAMETERS[key].provenance()

    def rule(self, key: str, *, threshold: float | str | None = None, value: float | str | None = None) -> AppliedRule:
        """Return the applied-rule record of ``key`` (value defaults to the effective parameter value)."""
        spec = PARAMETERS[key]
        return AppliedRule(key, self.value(key) if value is None else value, threshold, spec.unit, self.provenance(key))
