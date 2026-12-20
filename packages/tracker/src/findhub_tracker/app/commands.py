"""The read-only commands: ``status``, ``history`` and ``export``."""

import argparse
import asyncio
import csv
import io
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from findhub_contract import GatewayClient, GatewayError

from findhub_tracker.app.settings import TrackerSettings
from findhub_tracker.app.wiring import gateway_token
from findhub_tracker.domain.models import LocationFix, TrackedDevice
from findhub_tracker.persistence import queries
from findhub_tracker.persistence.database import SessionFactory
from findhub_tracker.services.clock import utcnow

_HEALTH_TIMEOUT_S = 5.0
_EXIT_USAGE = 2

EXPORT_COLUMNS = (
    "device_id",
    "device_name",
    "observed_at",
    "latitude",
    "longitude",
    "altitude_m",
    "accuracy_m",
    "source",
    "status",
    "semantic_label",
    "battery_pct",
    "received_at",
)


def _iso(dt: datetime) -> str:
    """Format an aware datetime as ISO 8601 UTC with a ``Z`` suffix."""
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _age(delta: timedelta) -> str:
    seconds = max(int(delta.total_seconds()), 0)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"
    return f"{seconds // 86400}d{seconds % 86400 // 3600:02d}h"


def _out(text: str) -> None:
    sys.stdout.write(text + "\n")


def _err(text: str) -> None:
    sys.stderr.write(text + "\n")


async def _gateway_line(settings: TrackerSettings) -> str:
    try:
        async with (
            asyncio.timeout(_HEALTH_TIMEOUT_S),
            GatewayClient.from_url(
                settings.gateway_url,
                token=gateway_token(settings),
                request_timeout_s=_HEALTH_TIMEOUT_S,
            ) as client,
        ):
            health = await client.health()
    except GatewayError, TimeoutError:
        return "gateway: unreachable"
    return f"gateway: {health.status.value} (auth {health.auth.state.value})"


async def status(settings: TrackerSettings, sessions: SessionFactory, *, no_gateway: bool) -> int:
    """Print gateway health and the last fix per device."""
    if not no_gateway:
        _out(await _gateway_line(settings))
    now = utcnow()
    async with sessions() as session:
        counts = await queries.count_fixes(session)
        devices = await queries.list_devices(session)
        last_fixes = {d.id: await queries.find_last_fix(session, d.id) for d in devices}
    if not devices:
        _out("no devices recorded yet")
    for d in devices:
        fix = last_fixes[d.id]
        count = counts.get(d.id, 0)
        if fix is None:
            _out(f"{d.name}  {d.id}  no fixes  fixes={count}")
            continue
        where = (
            f"{fix.latitude:.5f},{fix.longitude:.5f}" if fix.has_coordinates else "no coordinates"
        )
        acc = f"{fix.accuracy_m:.0f}m" if fix.accuracy_m is not None else "-"
        _out(
            f"{d.name}  {d.id}  last={_iso(fix.observed_at)} ({_age(now - fix.observed_at)} ago)"
            f"  {where}  accuracy={acc}  fixes={count}"
        )
    return 0


def _resolve(devices: Sequence[TrackedDevice], query: str) -> TrackedDevice | None:
    """Find a device by exact id, else by unique case-insensitive name; report failures."""
    for d in devices:
        if d.id == query:
            return d
    matches = [d for d in devices if d.name.casefold() == query.casefold()]
    if len(matches) == 1:
        return matches[0]
    candidates = matches or list(devices)
    problem = "ambiguous device name" if matches else "unknown device"
    _err(f"{problem}: {query!r}")
    for d in candidates:
        _err(f"  {d.name}  {d.id}")
    return None


def _row(fix: LocationFix, names: dict[str, str]) -> dict[str, Any]:
    return {
        "device_id": fix.device_id,
        "device_name": names.get(fix.device_id, ""),
        "observed_at": _iso(fix.observed_at),
        "latitude": fix.latitude,
        "longitude": fix.longitude,
        "altitude_m": fix.altitude_m,
        "accuracy_m": fix.accuracy_m,
        "source": fix.source,
        "status": fix.status,
        "semantic_label": fix.semantic_label,
        "battery_pct": fix.battery_pct,
        "received_at": _iso(fix.received_at),
    }


def _write_output(text: str, out: str) -> None:
    """Write ``text`` to stdout (``-``) or to the file ``out``."""
    if out == "-":
        sys.stdout.write(text)
    else:
        with open(out, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)


async def history(sessions: SessionFactory, args: argparse.Namespace) -> int:
    """Print recent fixes of one device."""
    async with sessions() as session:
        device = _resolve(await queries.list_devices(session), args.device)
        if device is None:
            return _EXIT_USAGE
        since = args.since
        if args.days is not None:
            since = utcnow() - timedelta(days=args.days)
        fixes = await queries.list_fixes(session, device.id, since=since, limit=args.limit)
    for fix in fixes:
        where = (
            f"{fix.latitude:.5f},{fix.longitude:.5f}" if fix.has_coordinates else "no coordinates"
        )
        acc = f"{fix.accuracy_m:.0f}m" if fix.accuracy_m is not None else "-"
        _out(f"{_iso(fix.observed_at)}  {where}  accuracy={acc}  {fix.source}/{fix.status}")
    return 0


async def export(sessions: SessionFactory, args: argparse.Namespace) -> int:
    """Write fixes as CSV or JSON to stdout or a file."""
    async with sessions() as session:
        devices = await queries.list_devices(session)
        device_id: str | None = None
        if args.device is not None:
            device = _resolve(devices, args.device)
            if device is None:
                return _EXIT_USAGE
            device_id = device.id
        fixes = await queries.list_fixes(session, device_id, since=args.since, until=args.until)
    names = {d.id: d.name for d in devices}
    rows = [_row(f, names) for f in fixes]
    buffer = io.StringIO()
    if args.format == "csv":
        writer = csv.DictWriter(buffer, fieldnames=EXPORT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    else:
        buffer.write(json.dumps(rows, indent=2) + "\n")
    _write_output(buffer.getvalue(), args.out)
    return 0
