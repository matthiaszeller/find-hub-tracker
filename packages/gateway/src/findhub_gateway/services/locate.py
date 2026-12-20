"""Locate orchestration: coalescing, concurrency cap and per-caller deadlines."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime

from findhub_contract import (
    MAX_LOCATE_TIMEOUT_S,
    Device,
    LocateResult,
    LocationReport,
    ProblemCode,
)

from findhub_gateway.clock import utcnow
from findhub_gateway.errors import ProblemError
from findhub_gateway.services.devices import DeviceCatalog
from findhub_gateway.services.ports import Backend, PushStatus

log = logging.getLogger(__name__)


def _normalise(reports: list[LocationReport]) -> list[LocationReport]:
    unique: list[LocationReport] = []
    for report in reports:
        if report not in unique:
            unique.append(report)
    return sorted(unique, key=lambda r: r.observed_at, reverse=True)


def _timeout_error(timeout_s: int) -> ProblemError:
    return ProblemError(
        ProblemCode.LOCATE_TIMEOUT,
        "Google accepted the request but no push arrived.",
        title=f"No location reply within {timeout_s} s",
    )


class LocateService:
    """Runs locates with one in-flight call per device and a global concurrency cap.

    A locate that ends in ``push_unavailable`` reports it to ``push`` (the watchdog).
    """

    def __init__(
        self,
        backend: Backend,
        catalog: DeviceCatalog,
        *,
        max_concurrent: int,
        push: PushStatus,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._backend = backend
        self._catalog = catalog
        self._push = push
        self._now = now
        self._sem = asyncio.Semaphore(max_concurrent)
        self._inflight: dict[str, asyncio.Task[list[LocationReport]]] = {}
        self._waiters: dict[str, int] = {}

    async def locate(self, device_id: str, timeout_s: int) -> LocateResult:
        requested_at = self._now()
        device = await self._catalog.get(device_id)
        if not self._push.is_ready():
            raise ProblemError(ProblemCode.PUSH_UNAVAILABLE, "FCM listener is not connected")

        key = device.id
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._run(device))
            self._inflight[key] = task
            task.add_done_callback(lambda t: self._finished(key, t))
        self._waiters[key] = self._waiters.get(key, 0) + 1
        try:
            async with asyncio.timeout(timeout_s):
                reports = await asyncio.shield(task)
        except TimeoutError:
            raise _timeout_error(timeout_s) from None
        finally:
            self._leave(key, task)
        return LocateResult(
            device_id=device.id,
            requested_at=requested_at,
            completed_at=self._now(),
            reports=_normalise(reports),
        )

    def _leave(self, key: str, task: asyncio.Task[list[LocationReport]]) -> None:
        """A caller stopped waiting; the last one out cancels the shared task."""
        if self._inflight.get(key) is not task:
            return
        self._waiters[key] -= 1
        if self._waiters[key] == 0 and not task.done():
            del self._inflight[key]
            del self._waiters[key]
            task.cancel()

    def _finished(self, key: str, task: asyncio.Task[list[LocationReport]]) -> None:
        if self._inflight.get(key) is task:
            del self._inflight[key]
            self._waiters.pop(key, None)
        exc = None if task.cancelled() else task.exception()
        if exc is not None and not isinstance(exc, ProblemError):
            log.error("locate failed", exc_info=exc)

    async def _run(self, device: Device) -> list[LocationReport]:
        """The shared call, bounded by the longest deadline a caller may ask for."""
        try:
            async with asyncio.timeout(MAX_LOCATE_TIMEOUT_S), self._sem:
                return await self._backend.locate(device.id, device.name)
        except TimeoutError:
            raise _timeout_error(MAX_LOCATE_TIMEOUT_S) from None
        except ProblemError as exc:
            if exc.code is ProblemCode.PUSH_UNAVAILABLE:
                self._push.report_failure()  # wakes the watchdog: check the channel now
            raise
