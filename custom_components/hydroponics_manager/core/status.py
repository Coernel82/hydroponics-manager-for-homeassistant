"""Result status (guiding principle 16): every computed result carries a machine-readable status.

Severity order (assumption, documented in docs/STATUS.md): valid < estimated < unknown < contradictory.
NOT_IMPLEMENTED is emitted only by dummy implementations. It is not part of the order: when a
result is derived from it, ``combine`` treats it as UNKNOWN and records the origin in ``causes``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from .texts import Note, note

#: Development switch (set by the test suite): every cause and assumption must be a keyed ``Note`` (decision 28).
STRICT_NOTES: bool | str = False  # True raises, "record" collects in PLAIN_NOTES (file:line, text)
PLAIN_NOTES: set[tuple[str, int, str]] = set()
_INHERITING = False


def _plain_note(text: object) -> None:
    """Report a cause or assumption that is not a keyed ``Note``: raise, or (mode "record") note where it was built.

    Only a ``Result`` built by the code of this package counts; one built by a test or by an injected source is left alone.
    """
    import traceback
    from pathlib import Path

    root = str(Path(__file__).resolve().parents[1])
    frames = [f for f in traceback.extract_stack() if f.filename != "<string>" and not f.filename.endswith("status.py")]
    if not frames or not frames[-1].filename.startswith(root):
        return
    if STRICT_NOTES == "record":
        PLAIN_NOTES.add((frames[-1].filename, frames[-1].lineno or 0, str(text)[:90]))
        return
    msg = f"core text without a key ({Path(frames[-1].filename).name}:{frames[-1].lineno}): {text!r}"
    raise TypeError(msg)


class ResultStatus(StrEnum):
    """Status of a computed result."""

    VALID = "valid"
    ESTIMATED = "estimated"
    UNKNOWN = "unknown"
    NOT_IMPLEMENTED = "not_implemented"
    CONTRADICTORY = "contradictory"


_SEVERITY = {
    ResultStatus.VALID: 0,
    ResultStatus.ESTIMATED: 1,
    ResultStatus.UNKNOWN: 2,
    ResultStatus.NOT_IMPLEMENTED: 2,
    ResultStatus.CONTRADICTORY: 3,
}

#: Statuses that may trigger automatic control (estimated only where explicitly allowed).
CONTROL_STATUSES = frozenset({ResultStatus.VALID, ResultStatus.ESTIMATED})


@dataclass(frozen=True, slots=True)
class Result[T]:
    """A value together with its status, the assumptions behind it and the causes of a downgrade."""

    value: T | None
    status: ResultStatus
    assumptions: tuple[str, ...] = field(default_factory=tuple)
    causes: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        """In strict mode every cause and assumption must be a keyed ``Note``."""
        if STRICT_NOTES and not _INHERITING:
            for text in (*self.assumptions, *self.causes):
                if not isinstance(text, Note):
                    _plain_note(text)

    @classmethod
    def valid(cls, value: T) -> Result[T]:
        """Return a valid result."""
        return cls(value, ResultStatus.VALID)

    @classmethod
    def estimated(cls, value: T, assumptions: Iterable[str]) -> Result[T]:
        """Return an estimate; the assumptions must be named."""
        assumptions = tuple(assumptions)
        if not assumptions:
            msg = "An estimated result must name its assumptions"
            raise ValueError(msg)
        return cls(value, ResultStatus.ESTIMATED, assumptions=assumptions)

    @classmethod
    def unknown(cls, *causes: str) -> Result[T]:
        """Return an unknown result (missing or ambiguous input); several causes are kept as they are."""
        return cls(None, ResultStatus.UNKNOWN, causes=tuple(causes))

    @classmethod
    def not_implemented(cls, origin: str) -> Result[T]:
        """Return the result of a dummy implementation. ``origin`` names the dummy."""
        return cls(None, ResultStatus.NOT_IMPLEMENTED, causes=(note("status.dummy", origin=origin),))

    @classmethod
    def contradictory(cls, *causes: str) -> Result[T]:
        """Return a contradictory result."""
        return cls(None, ResultStatus.CONTRADICTORY, causes=tuple(causes))

    @property
    def allows_control(self) -> bool:
        """Return True if automatic control may use this result."""
        return allows_control(self.status)


def allows_control(status: ResultStatus) -> bool:
    """Only valid and (where explicitly allowed) estimated results may trigger control."""
    return status in CONTROL_STATUSES


def combine_status(inputs: Iterable[Result]) -> tuple[ResultStatus, tuple[str, ...], tuple[str, ...]]:
    """Combine input results: the worst input wins; NOT_IMPLEMENTED becomes UNKNOWN with its origin kept.

    Returns ``(status, assumptions, causes)``. With no inputs the status is VALID.
    """
    worst = ResultStatus.VALID
    assumptions: list[str] = []
    causes: list[str] = []
    for item in inputs:
        status = item.status
        if status is ResultStatus.NOT_IMPLEMENTED:
            status = ResultStatus.UNKNOWN
            causes.extend(note("status.not_implemented", origin=c) for c in item.causes)
        else:
            causes.extend(item.causes)
        assumptions.extend(item.assumptions)
        if _SEVERITY[status] > _SEVERITY[worst]:
            worst = status
    return worst, tuple(dict.fromkeys(assumptions)), tuple(dict.fromkeys(causes))


def combine[T](value: T, inputs: Iterable[Result]) -> Result[T]:
    """Build a result for ``value`` whose status is the worst status of ``inputs``.

    The value is dropped (None) when the combined status is not usable.
    """
    status, assumptions, causes = combine_status(inputs)
    global _INHERITING  # noqa: PLW0603
    _INHERITING = True  # the texts come from the inputs (an injected source may deliver plain text): not an emission here
    try:
        if status in (ResultStatus.UNKNOWN, ResultStatus.CONTRADICTORY):
            return Result(None, status, assumptions, causes)
        return Result(value, status, assumptions, causes)
    finally:
        _INHERITING = False
