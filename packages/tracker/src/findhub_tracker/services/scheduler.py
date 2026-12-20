"""The polling loop: one cycle per interval, probing the gateway early after a skipped one."""

import asyncio
import logging
from dataclasses import dataclass

from findhub_contract import GatewayClient, GatewayError

from findhub_tracker.adapters.heartbeat import Heartbeat
from findhub_tracker.domain.health import is_locatable, skip_reason
from findhub_tracker.services.poll_cycle import PollCycle

_log = logging.getLogger(__name__)


async def _wait(stop: asyncio.Event, delay: float) -> None:
    """Sleep ``delay`` seconds, or until ``stop`` is set."""
    try:
        async with asyncio.timeout(delay):
            await stop.wait()
    except TimeoutError:
        pass


@dataclass(frozen=True, kw_only=True)
class Scheduler:
    """Runs ``PollCycle`` at a fixed rate."""

    cycle: PollCycle
    client: GatewayClient
    heartbeat: Heartbeat | None
    poll_interval_s: float
    retry_interval_s: float

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Run cycles at a fixed rate until ``stop`` is set.

        After a skipped cycle, ``GET /health`` is probed every ``retry_interval_s``; once the
        gateway is locatable a full cycle runs at once and the schedule restarts from it.
        Probes never feed the health rules, the notifier or the heartbeat.

        This is the outermost loop: an unexpected error is logged and the heartbeat told, then
        the next cycle runs on schedule.
        """
        loop = asyncio.get_running_loop()
        early = False
        while not stop.is_set():
            # Fixed rate; an overrunning cycle starts the next one at once (no backlog).
            deadline = loop.time() + self.poll_interval_s
            try:
                early = await self._cycle_then_wait(stop, deadline, early=early)
            except Exception:
                _log.exception("cycle failed")
                if self.heartbeat is not None:
                    await self.heartbeat.ping(ok=False)
                early = False
                await _wait(stop, max(0.0, deadline - loop.time()))

    async def _cycle_then_wait(self, stop: asyncio.Event, deadline: float, *, early: bool) -> bool:
        """Run one cycle, then wait for the next. True if the next one starts early."""
        skipped = (await self.cycle.run(early=early)).skipped
        if skipped and self.retry_interval_s < self.poll_interval_s:
            return await self._probe_until(stop, deadline)
        await _wait(stop, max(0.0, deadline - asyncio.get_running_loop().time()))
        return False

    async def _probe_until(self, stop: asyncio.Event, deadline: float) -> bool:
        """Probe health every ``retry_interval_s`` until ``deadline``; True if the gateway is up."""
        loop = asyncio.get_running_loop()
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0 or stop.is_set():
                return False
            await _wait(stop, min(self.retry_interval_s, remaining))
            remaining = deadline - loop.time()
            if remaining <= 0 or stop.is_set():
                return False
            try:
                async with asyncio.timeout(remaining):
                    health = await self.client.health()
            except TimeoutError:
                return False
            except GatewayError as e:
                _log.debug("health probe failed: %r", e)
                continue
            if is_locatable(health):
                return True
            _log.debug("health probe: %s", skip_reason(health))
