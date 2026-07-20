"""Clock port for deterministic, injectable time.

External time is a system we do not own (per the billing testing policy), so it
is abstracted behind a small port. Production code uses :class:`SystemClock`
(real UTC); tests inject a fixed/controllable clock to make time-dependent
behaviour (e.g. credit expiration) deterministic.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol, runtime_checkable


@runtime_checkable
class ClockPort(Protocol):
    """Abstract source of the current time."""

    def now(self) -> datetime:
        """Return the current time as a timezone-aware UTC ``datetime``."""
        ...


class SystemClock:
    """Default :class:`ClockPort` backed by the real system UTC clock."""

    def now(self) -> datetime:
        """Return the current wall-clock time in UTC."""
        return datetime.now(UTC)
