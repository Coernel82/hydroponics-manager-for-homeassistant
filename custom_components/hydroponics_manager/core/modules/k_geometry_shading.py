"""Module K "Geometrisches Modell und Verschattung" (spec section 5, K). Stage: V2.

The geometry data itself belongs to module A (stage V1). Results are a relative direct sunlit fraction, never
absolute PPFD/DLI (module E) and never heat yield (module L).

Model (pure Python, no numpy; ray casting adapted from the owner's collector shading template):

* Greenhouse frame: x/y in the floor plan (m), z up. ``Greenhouse.compass_angle`` is the compass direction of the
  x-axis; a sun at compass azimuth ``az`` points to the plan angle ``compass_angle - az`` (counter-clockwise from x).
* A slot is a point. It is sunlit (1.0) when the sun is above the horizon profile, the slot faces the sun (if its
  orientation is stored) and the ray towards the sun hits no body of another spot. Otherwise 0.0.
* Bodies of other spots are vertical cylinders or boxes (box length along the spot heading, plan direction
  ``(cos h, -sin h)``; a planar container faces its heading, so its length runs at 90 deg to it). Spots whose body size is missing are not considered and named in the assumptions.
* The site (latitude, longitude, elevation, time zone) is not part of the greenhouse record; it is injected with
  ``set_location``. Without it every operation is unknown.
* Not modelled (always named as assumptions): frame bars and roof structure, the finite size of the slot and of the
  solar disc, the plant itself. ``sunlit_fraction`` stays geometric (module E multiplies by its own glazing value).
* Stage W3-D: the daily value also comes weighted by sin(sun elevation) (developer decision 2) and, for the assumed
  gable house (``core.envelope``), multiplied by the light transmission of the wall or roof face the sun ray passes
  (own value or the sourced catalogue): ``transmitted_fraction``; ``None`` when a passed face has no known value.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo

from ..envelope import exit_surface, surface_transmissions
from ..errors import DomainError
from ..interfaces import SunPosition
from ..model.common import BodyShape, OrientationModel
from ..model.container import ContainerType, Slot, Spot
from ..model.greenhouse import Greenhouse, HorizonProfile
from ..status import Result, ResultStatus, combine
from .base import FunctionModule, ModuleInfo, Stage
from ..texts import note

_SAMPLE_MINUTES = 15
_EPS = 1e-9


@dataclass(frozen=True, slots=True)
class DailySunlight:
    """Relative direct sunlight of one slot over a day (0..1), as daily value and curve."""

    slot_id: str
    day: date
    daily_fraction: float
    curve: tuple[tuple[datetime, float], ...]
    #: Stage W3-D: direct sunlit share weighted by sin(elevation) (decision 2), and that share times the light
    #: transmission of the face the ray passes (``None`` when unknown); ``surface_shares``: weighted sunlit share per face.
    weighted_fraction: float | None = None
    transmitted_fraction: float | None = None
    surface_shares: dict[str, float] | None = None


@dataclass(frozen=True, slots=True)
class GlazingShading:
    """Shading of the glazing surfaces by the surroundings (horizon profile), input for module L."""

    greenhouse_id: str
    when: datetime
    sunlit_fraction_by_surface: dict[str, float]


@dataclass(frozen=True, slots=True)
class SiteLocation:
    """Where the greenhouse stands: needed for the sun position and for the local day."""

    latitude: float
    longitude: float
    elevation_m: float
    timezone: tzinfo


@dataclass(frozen=True, slots=True)
class _Body:
    """An obstacle in greenhouse coordinates."""

    spot_id: str
    shape: BodyShape
    x: float
    y: float
    z: float
    height: float
    heading_deg: float
    diameter: float = 0.0
    length: float = 0.0
    width: float = 0.0


def interpolate_horizon(points: tuple[tuple[float, float], ...], azimuth: float) -> float:
    """Return the horizon elevation (deg) at a compass azimuth, linear and circular between the points."""
    ordered = sorted(points)
    if len(ordered) == 1:
        return ordered[0][1]
    az = azimuth % 360.0
    before = next((p for p in reversed(ordered) if p[0] <= az), (ordered[-1][0] - 360.0, ordered[-1][1]))
    after = next((p for p in ordered if p[0] > az), (ordered[0][0] + 360.0, ordered[0][1]))
    span = after[0] - before[0]
    return before[1] + (after[1] - before[1]) * ((az - before[0]) / span)


def sun_direction(azimuth: float, elevation: float, compass_angle: float) -> tuple[float, float, float]:
    """Return the unit vector towards the sun in greenhouse coordinates."""
    theta = math.radians(compass_angle - azimuth)
    el = math.radians(elevation)
    return math.cos(el) * math.cos(theta), math.cos(el) * math.sin(theta), math.sin(el)


def _inside_polygon(x: float, y: float, polygon: tuple[tuple[float, float], ...]) -> bool:
    inside = False
    j = len(polygon) - 1
    for i, (xi, yi) in enumerate(polygon):
        xj, yj = polygon[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _hits_cylinder(o: tuple[float, float, float], d: tuple[float, float, float], b: _Body) -> bool:
    radius = b.diameter / 2
    ox, oy = o[0] - b.x, o[1] - b.y
    a = d[0] ** 2 + d[1] ** 2
    top = b.z + b.height
    if a < _EPS:  # ray is vertical: hits only if it starts inside the circle and below the top
        return ox * ox + oy * oy <= radius * radius and o[2] < top and d[2] > 0 and o[2] >= b.z
    half_b = ox * d[0] + oy * d[1]
    c = ox * ox + oy * oy - radius * radius
    disc = half_b * half_b - a * c
    if disc < 0:
        return False
    root = math.sqrt(disc)
    for t in ((-half_b - root) / a, (-half_b + root) / a):
        if t > _EPS and b.z <= o[2] + t * d[2] <= top:
            return True
    return False


def _hits_box(o: tuple[float, float, float], d: tuple[float, float, float], b: _Body) -> bool:
    h = math.radians(b.heading_deg)
    ch, sh = math.cos(h), math.sin(h)
    dx, dy = o[0] - b.x, o[1] - b.y
    origin = (dx * ch - dy * sh, dx * sh + dy * ch, o[2])
    direction = (d[0] * ch - d[1] * sh, d[0] * sh + d[1] * ch, d[2])
    low = (-b.length / 2, -b.width / 2, b.z)
    high = (b.length / 2, b.width / 2, b.z + b.height)
    t_min, t_max = _EPS, math.inf
    for axis in range(3):
        if abs(direction[axis]) < _EPS:
            if not low[axis] <= origin[axis] <= high[axis]:
                return False
            continue
        t1 = (low[axis] - origin[axis]) / direction[axis]
        t2 = (high[axis] - origin[axis]) / direction[axis]
        t_min = max(t_min, min(t1, t2))
        t_max = min(t_max, max(t1, t2))
        if t_min > t_max:
            return False
    return True


def ray_hits_body(origin: tuple[float, float, float], direction: tuple[float, float, float], body: _Body) -> bool:
    """Return True if the ray (t > 0) hits the body. A ray starting inside the body does not count."""
    if body.shape is BodyShape.CYLINDER:
        inside = (
            (origin[0] - body.x) ** 2 + (origin[1] - body.y) ** 2 <= (body.diameter / 2) ** 2
            and body.z <= origin[2] <= body.z + body.height
        )
        return not inside and _hits_cylinder(origin, direction, body)
    h = math.radians(body.heading_deg)
    dx, dy = origin[0] - body.x, origin[1] - body.y
    u, v = dx * math.cos(h) - dy * math.sin(h), dx * math.sin(h) + dy * math.cos(h)
    inside = (
        abs(u) <= body.length / 2 and abs(v) <= body.width / 2 and body.z <= origin[2] <= body.z + body.height
    )
    return not inside and _hits_box(origin, direction, body)


class _Calculator:
    """``ShadingCalculator`` implementation backed by the module."""

    def __init__(self, module: GeometryShadingModule) -> None:
        self._module = module

    def sunlit_fraction(self, greenhouse_id: str, slot_id: str, when: datetime) -> Result[float]:
        return self._module.sunlit_fraction(slot_id, when, greenhouse_id=greenhouse_id)


class GeometryShadingModule(FunctionModule):
    """Module K: ray-cast sunlit fraction of slots, daily curve and horizon shading of glazing surfaces."""

    info = ModuleInfo(
        code="K",
        key="geometry_shading",
        stage=Stage.V2,
        operations=("relative_daily_sunlight", "sunlit_fraction", "glazing_shading"),
    )

    location: SiteLocation | None = None

    def set_location(self, location: SiteLocation | None) -> None:
        """Set (or clear) the site used for the sun position."""
        self.location = location

    def shading_calculator(self) -> _Calculator:
        """Return this module as a ``ShadingCalculator`` for other modules."""
        return _Calculator(self)

    # -- helpers ---------------------------------------------------------------------------------------------

    def _get[T](self, cls: type[T], record_id: str | None) -> T | None:
        repo = self.context.repository
        if repo is None or not record_id:
            return None
        try:
            record = repo.get(cls, record_id)  # type: ignore[arg-type]
        except DomainError:
            return None
        return None if record.archived else record  # type: ignore[return-value]

    def _sun(self, when: datetime) -> Result[SunPosition]:
        loc = self.location
        if loc is None:
            return Result.unknown(note("shading.site_location_latitude_longitude_elevati"))
        if when.tzinfo is None:
            return Result.unknown(note("shading.time_must_time_zone_aware"))
        return self.context.interfaces.sun_position.position(when, loc.latitude, loc.longitude, loc.elevation_m)

    def _horizon(self, greenhouse: Greenhouse) -> Result[tuple[tuple[float, float], ...]]:
        """Return the horizon points; an unset profile is an explicit flat-horizon assumption."""
        if greenhouse.horizon_profile_id is None:
            return Result.estimated((), [note("shading.no_horizon_profile_set_flat")])
        profile = self._get(HorizonProfile, greenhouse.horizon_profile_id)
        if profile is None:
            return Result.unknown(note(
                "shading.horizon_profile_not_found",
                horizon_profile_id=greenhouse.horizon_profile_id,
            ))
        if not profile.points:
            return Result.estimated((), [note("shading.horizon_profile_has_no_points")])
        return Result.valid(profile.points)

    def _bodies(self, own_spot_id: str) -> tuple[list[_Body], list[str]]:
        repo = self.context.repository
        bodies: list[_Body] = []
        skipped: list[str] = []
        if repo is None:
            return bodies, skipped
        for spot in repo.list(Spot):
            if spot.archived or spot.id == own_spot_id:  # type: ignore[attr-defined]
                continue
            ctype = self._lookup_container_type(spot.container_type_id)  # type: ignore[attr-defined]
            body = _make_body(spot, ctype) if ctype is not None else None
            if body is None:
                skipped.append(spot.id)  # type: ignore[attr-defined]
            else:
                bodies.append(body)
        return bodies, skipped

    def _lookup_container_type(self, type_id: str) -> ContainerType | None:
        for repo in (self.context.global_repository, self.context.repository):
            if repo is None:
                continue
            try:
                found = repo.get(ContainerType, type_id)
            except DomainError:
                continue
            return found  # type: ignore[return-value]
        return None

    def _slot_context(
        self, slot_id: str, greenhouse_id: str | None
    ) -> tuple[Slot, Spot, Greenhouse] | Result:
        slot = self._get(Slot, slot_id)
        if slot is None:
            return Result.unknown(note("planning.slot_not_found", slot_id=slot_id))
        spot = self._get(Spot, slot.spot_id)
        if spot is None:
            return Result.unknown(note("shading.spot_slot_not_found", slot_id=slot_id))
        if greenhouse_id is not None and spot.greenhouse_id != greenhouse_id:
            return Result.unknown(note(
                "shading.slot_not_greenhouse",
                slot_id=slot_id,
                greenhouse_id=greenhouse_id,
            ))
        greenhouse = self._get(Greenhouse, spot.greenhouse_id)
        if greenhouse is None:
            return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=spot.greenhouse_id))
        missing = [
            name
            for name, value in (
                ("slot x", slot.x),
                ("slot y", slot.y),
                ("slot z", slot.z),
                ("greenhouse floor_plan (3+ points)", greenhouse.floor_plan if len(greenhouse.floor_plan) >= 3 else None),  # noqa: PLR2004
                ("greenhouse eave_height", greenhouse.eave_height),
                ("greenhouse ridge_height", greenhouse.ridge_height),
            )
            if value is None
        ]
        if missing:
            return Result.unknown(note("lighting.missing", missing=', '.join(missing)))
        assert slot.x is not None and slot.y is not None and slot.z is not None  # noqa: S101
        assert greenhouse.ridge_height is not None  # noqa: S101
        if not _inside_polygon(slot.x, slot.y, greenhouse.floor_plan) or not 0 <= slot.z <= greenhouse.ridge_height:
            return Result.contradictory(note(
                "shading.slot_lies_outside_greenhouse_shell",
                slot_id=slot_id,
            ))
        return slot, spot, greenhouse

    # -- operations ------------------------------------------------------------------------------------------

    def sunlit_fraction(self, slot_id: str, when: datetime, *, greenhouse_id: str | None = None) -> Result[float]:
        """Compute the direct sunlit fraction (0..1) of a slot at one time.

        Needs the site location, the greenhouse shell (floor plan, eave and ridge height) and slot coordinates;
        anything missing gives unknown. Result is 0.0 at night, below the horizon profile, when the stored slot
        orientation faces away from the sun, or when another spot's body shades the slot. Always an estimate: the
        assumptions list what is not modelled.
        """
        ctx = self._slot_context(slot_id, greenhouse_id)
        if isinstance(ctx, Result):
            return ctx
        slot, spot, greenhouse = ctx
        horizon = self._horizon(greenhouse)
        sun = self._sun(when)
        if sun.value is None or horizon.status in (ResultStatus.UNKNOWN, ResultStatus.CONTRADICTORY):
            return combine(0.0, [sun, horizon])
        bodies, skipped = self._bodies(spot.id)
        assumptions = [
            note("shading.frame_bars_roof_structure_glazing"),
            note("shading.slot_point_sun_point_source"),
            *sun.assumptions,
            *horizon.assumptions,
        ]
        if skipped:
            assumptions.append(note("shading.spots_without_known_body_size", skipped=', '.join(skipped)))
        if slot.azimuth is None:
            assumptions.append(note("shading.slot_orientation_not_set_self"))
        value = self._evaluate(sun.value, horizon.value or (), slot, greenhouse, bodies)
        return Result.estimated(value, assumptions)

    @staticmethod
    def _evaluate(
        sun: SunPosition, horizon: tuple[tuple[float, float], ...], slot: Slot, greenhouse: Greenhouse, bodies: list[_Body]
    ) -> float:
        if sun.elevation <= 0:
            return 0.0
        if horizon and sun.elevation <= interpolate_horizon(horizon, sun.azimuth):
            return 0.0
        if slot.azimuth is not None and math.cos(math.radians(sun.azimuth - slot.azimuth)) <= 0:
            return 0.0
        direction = sun_direction(sun.azimuth, sun.elevation, greenhouse.compass_angle)
        origin = (slot.x, slot.y, slot.z)  # type: ignore[assignment]
        return 0.0 if any(ray_hits_body(origin, direction, b) for b in bodies) else 1.0  # type: ignore[arg-type]

    def relative_daily_sunlight(self, slot_id: str, day: date) -> Result[DailySunlight]:
        """Compute the relative direct sunlight of a slot over a local day (curve and daily value).

        The curve samples the local day every 15 minutes. The daily value is the share of the daylight samples
        (sun above the horizon) in which the slot is sunlit; a day without sunlight is unknown (nothing to relate to).
        """
        if self.location is None:
            return Result.unknown(note("shading.site_location_latitude_longitude_elevati"))
        tz = self.location.timezone
        start = datetime(day.year, day.month, day.day, tzinfo=tz)
        end = datetime(day.year, day.month, day.day, tzinfo=tz) + timedelta(days=1)
        # Step in UTC so daylight-saving days have 23 or 25 hours.
        utc_start, utc_end = start.astimezone(UTC), end.astimezone(UTC)
        curve: list[tuple[datetime, float]] = []
        results: list[Result[float]] = []
        daylight = 0
        sunlit = 0.0
        weights = weighted = 0.0
        transmitted: float | None = 0.0
        per_face: dict[str, float] = {}
        unknown_faces: set[str] = set()
        ctx = self._slot_context(slot_id, None)
        shell = None if isinstance(ctx, Result) else ctx
        taus = surface_transmissions(shell[2]) if shell is not None else {}
        moment = utc_start
        while moment < utc_end:
            result = self.sunlit_fraction(slot_id, moment)
            if result.value is None:
                return combine(None, [result])  # type: ignore[arg-type]
            results.append(result)
            sun = self._sun(moment)
            if sun.value is not None and sun.value.elevation > 0:
                daylight += 1
                sunlit += result.value
                weight = math.sin(math.radians(sun.value.elevation))
                weights += weight
                weighted += weight * result.value
                if result.value > 0 and shell is not None:
                    slot, _, greenhouse = shell
                    direction = sun_direction(sun.value.azimuth, sun.value.elevation, greenhouse.compass_angle)
                    face = exit_surface(greenhouse, (slot.x, slot.y, slot.z), direction)  # type: ignore[arg-type]
                    tau = taus.get(face) if face is not None else None
                    if face is not None:
                        per_face[face] = per_face.get(face, 0.0) + weight * result.value
                    if tau is None:
                        unknown_faces.add(face or "roof (not derivable)")
                        transmitted = None
                    elif transmitted is not None:
                        transmitted += weight * result.value * tau
            curve.append((moment.astimezone(tz), result.value))
            moment += timedelta(minutes=_SAMPLE_MINUTES)
        if daylight == 0:
            return Result.unknown(note("shading.sun_does_not_rise_on"))
        value = DailySunlight(
            slot_id, day, sunlit / daylight, tuple(curve),
            weighted_fraction=weighted / weights if weights > 0 else None,
            transmitted_fraction=transmitted / weights if transmitted is not None and weights > 0 else None,
            surface_shares={k: v / weights for k, v in sorted(per_face.items())} if weights > 0 else None,
        )  # fmt: skip
        notes = [
            note("shading.weighted_transmitted_values_weight_each"),
            note("shading.transmitted_direct_light_only_times"),
        ]
        if unknown_faces:
            notes.append(note("shading.light_transmission_unknown_for", faces=", ".join(sorted(unknown_faces))))
        return combine(value, [*results, Result.estimated(None, notes)])

    def glazing_shading(self, greenhouse_id: str, when: datetime) -> Result[GlazingShading]:
        """Compute the shading of the glazing surfaces by the surroundings (horizon profile).

        Every stored glazing face gets 1.0 when the sun is above the horizon profile and 0.0 otherwise (the horizon
        does not depend on the face). Whether the sun hits a face at all (incidence angle) and the heat gain itself
        are left to module L. Without any glazing face the result is unknown.
        """
        greenhouse = self._get(Greenhouse, greenhouse_id)
        if greenhouse is None:
            return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
        if not greenhouse.glazing:
            return Result.unknown(note("shading.greenhouse_has_no_glazing_faces"))
        horizon = self._horizon(greenhouse)
        sun = self._sun(when)
        if sun.value is None or horizon.status in (ResultStatus.UNKNOWN, ResultStatus.CONTRADICTORY):
            return combine(None, [sun, horizon])  # type: ignore[arg-type]
        above = sun.value.elevation > 0 and not (
            horizon.value and sun.value.elevation <= interpolate_horizon(horizon.value, sun.value.azimuth)
        )
        fraction = 1.0 if above else 0.0
        value = GlazingShading(greenhouse_id, when, dict.fromkeys(greenhouse.glazing, fraction))
        assumptions = [
            note("shading.only_horizon_profile_shades_glazing"),
            *sun.assumptions,
            *horizon.assumptions,
        ]
        return Result.estimated(value, assumptions)

    def probe(self) -> dict[str, Result]:
        """Call every operation with minimal neutral input."""
        when = datetime(2026, 1, 1, tzinfo=UTC)
        return {
            "relative_daily_sunlight": self.relative_daily_sunlight("probe", when.date()),
            "sunlit_fraction": self.sunlit_fraction("probe", when),
            "glazing_shading": self.glazing_shading("probe", when),
        }


def _make_body(spot: Spot, ctype: ContainerType) -> _Body | None:
    """Build an obstacle from a spot and its container type; None if the body size is not fully known."""
    if ctype.body_height is None:
        return None
    if ctype.body_shape is BodyShape.CYLINDER:
        if ctype.body_diameter is None:
            return None
        return _Body(
            spot.id, ctype.body_shape, spot.x, spot.y, spot.z, ctype.body_height, spot.heading,
            diameter=ctype.body_diameter,
        )
    if ctype.body_length is None or ctype.body_width is None:
        return None
    # a planar container (plant wall) faces its heading: its length runs along the face, 90 deg to the heading
    axis = spot.heading + 90.0 if ctype.orientation_model is OrientationModel.PLANAR else spot.heading
    return _Body(
        spot.id, ctype.body_shape, spot.x, spot.y, spot.z, ctype.body_height, axis,
        length=ctype.body_length, width=ctype.body_width,
    )
