"""Retention tests: pruning once per 24 hours and retrying after a failure."""

from datetime import datetime

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from findhub_tracker.persistence import queries
from findhub_tracker.persistence.database import SessionFactory

from ..fakes import Env, database_error, gateway_with, report, result


async def test_prune_runs_once_per_24h(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = Env(gateway_with(result(report())), sessions)
    calls = _record_prunes(monkeypatch)
    await env.cycle.run()
    await env.cycle.run()
    assert len(calls) == 1
    env.clock.advance(hours=23)
    await env.cycle.run()
    assert len(calls) == 1
    env.clock.advance(hours=1)
    await env.cycle.run()
    assert len(calls) == 2


def _record_prunes(monkeypatch: pytest.MonkeyPatch, *, fail_first: int = 0) -> list[object]:
    """Replace ``prune_fixes`` with a recording one that fails its first ``fail_first`` calls."""
    calls: list[object] = []
    real = queries.prune_fixes

    async def prune(session: AsyncSession, older_than: datetime) -> int:
        calls.append(older_than)
        if len(calls) <= fail_first:
            raise database_error()
        return await real(session, older_than)

    monkeypatch.setattr(queries, "prune_fixes", prune)
    return calls


async def test_failed_prune_is_retried_next_cycle(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record_prunes(monkeypatch, fail_first=1)
    env = Env(gateway_with(result(report())), sessions)
    for _ in range(3):
        await env.cycle.run()
    assert len(calls) == 2


async def test_prune_bug_does_not_stop_the_cycles_fixes_or_notifications(
    sessions: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def prune(session: AsyncSession, older_than: datetime) -> int:
        raise RuntimeError("bug")

    monkeypatch.setattr(queries, "prune_fixes", prune)
    env = Env(gateway_with(result(report(0)), result(report(10, lat=50.1))), sessions)
    with pytest.raises(RuntimeError):
        await env.cycle.run()
    assert len(await env.fixes()) == 1
    with pytest.raises(RuntimeError):
        await env.cycle.run()
    assert len(await env.fixes()) == 2
    assert env.titles() == ["Phone moved"]
