"""Deleting old fixes."""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError

from findhub_tracker.persistence import queries
from findhub_tracker.persistence.database import SessionFactory

_log = logging.getLogger(__name__)

_PRUNE_EVERY = timedelta(hours=24)


@dataclass
class Retention:
    """Deletes fixes older than ``retention_days``, at most once per 24 hours."""

    sessions: SessionFactory
    retention_days: int
    _last_prune: datetime | None = field(default=None, init=False)

    async def prune_if_due(self, at: datetime) -> None:
        """Prune if the last successful prune was 24 hours or more before ``at``.

        A database failure is logged; the next call tries again.
        """
        if self._last_prune is not None and at - self._last_prune < _PRUNE_EVERY:
            return
        cutoff = at - timedelta(days=self.retention_days)
        try:
            async with self.sessions() as session, session.begin():
                deleted = await queries.prune_fixes(session, cutoff)
        except SQLAlchemyError:
            _log.exception("pruning failed")
        else:
            self._last_prune = at
            _log.info("pruned %d old fixes", deleted)
