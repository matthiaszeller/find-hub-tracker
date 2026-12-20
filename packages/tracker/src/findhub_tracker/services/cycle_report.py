"""What a polling cycle found and decided, and the report and log line made from it."""

import logging
from dataclasses import dataclass, field
from datetime import datetime

from findhub_contract import Health

from findhub_tracker.domain.events import DomainEvent
from findhub_tracker.domain.health import is_healthy, is_locatable, skip_reason

_log = logging.getLogger("findhub_tracker.services.poll_cycle")


@dataclass(frozen=True)
class CycleReport:
    """What one cycle did."""

    started_at: datetime
    healthy: bool
    located: int
    failed: int
    new_fixes: int
    events: int
    skipped: bool = False
    """True if the gateway was not locatable (so probing ``/health`` may retry sooner).

    A failed device listing is not a skip: it stays on the regular schedule.
    """


@dataclass
class CycleRun:
    """What one cycle has found and decided so far."""

    at: datetime
    early: bool
    health: Health | None = None
    devices_error: str | None = None
    saved: bool = True
    located: int = 0
    failed: int = 0
    new_fixes: int = 0
    events: list[DomainEvent] = field(default_factory=list)

    @property
    def can_locate(self) -> bool:
        """Whether the gateway allowed locating this cycle."""
        return is_locatable(self.health)

    @property
    def healthy(self) -> bool:
        """The gateway is fully fine, the device list arrived and the fixes were stored."""
        return is_healthy(self.health) and self.devices_error is None and self.saved

    def report(self) -> CycleReport:
        """Summarise the cycle."""
        return CycleReport(
            started_at=self.at,
            healthy=self.healthy,
            located=self.located,
            failed=self.failed,
            new_fixes=self.new_fixes,
            events=len(self.events),
            skipped=not self.can_locate,
        )

    def log_summary(self) -> None:
        """Write the cycle's one log line."""
        prefix = "cycle (early, gateway recovered)" if self.early else "cycle"
        if not self.can_locate:
            _log.info("%s skipped: %s", prefix, skip_reason(self.health))
        elif self.devices_error is not None:
            _log.info("%s: device list failed (%s)", prefix, self.devices_error)
        else:
            _log.info(
                "%s: located=%d failed=%d new_fixes=%d events=%d",
                prefix,
                self.located,
                self.failed,
                self.new_fixes,
                len(self.events),
            )
