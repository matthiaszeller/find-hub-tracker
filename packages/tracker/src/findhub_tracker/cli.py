"""Command line interface: ``findhub-tracker run | status | history | export``."""

import argparse
import asyncio
import csv
import io
import json
import logging
import signal
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from findhub_contract import GatewayClient, GatewayError

from findhub_tracker.domain import DeviceInfo, LocationFix
from findhub_tracker.heartbeat import Heartbeat
from findhub_tracker.notify import build_notifier
from findhub_tracker.service import TrackerService, utcnow
from findhub_tracker.settings import TrackerSettings
from findhub_tracker.store import Store

_HEALTH_TIMEOUT_S = 5.0
_EXIT_USAGE = 2

_EXPORT_COLUMNS = (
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


def _parse_time(text: str) -> datetime:
    """Parse an ISO 8601 timestamp; naive values are taken as UTC."""
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid ISO timestamp: {text!r}") from exc
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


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


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="findhub-tracker", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("run", help="poll the gateway until stopped")

    status = sub.add_parser("status", help="gateway health and the last fix per device")
    status.add_argument("--no-gateway", action="store_true", help="skip the gateway health check")

    history = sub.add_parser("history", help="recent fixes of one device")
    history.add_argument("device", help="device id or (unique, case-insensitive) name")
    window = history.add_mutually_exclusive_group()
    window.add_argument("--since", type=_parse_time, metavar="ISO")
    window.add_argument("--days", type=float, metavar="N")
    history.add_argument("--limit", type=int, default=50)

    export = sub.add_parser("export", help="dump fixes as CSV or JSON")
    export.add_argument("--format", choices=("csv", "json"), default="csv")
    export.add_argument("--device", metavar="D", help="device id or name; default: all")
    export.add_argument("--since", type=_parse_time, metavar="ISO")
    export.add_argument("--until", type=_parse_time, metavar="ISO")
    export.add_argument("--out", default="-", metavar="PATH", help="output file; '-' is stdout")
    return parser


def _setup_logging(level: str) -> None:
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    for handler in logging.getLogger().handlers:
        if handler.formatter is not None:
            handler.formatter.converter = time.gmtime


def _token(settings: TrackerSettings) -> str | None:
    return settings.gateway_token.get_secret_value() if settings.gateway_token else None


async def _run(settings: TrackerSettings) -> None:
    store = await asyncio.to_thread(Store.from_url, settings.database_url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    gateway = GatewayClient.from_url(
        settings.gateway_url, token=_token(settings), locate_timeout_s=settings.locate_timeout_s
    )
    # The heartbeat gets its own client: the bearer token must never reach its URL.
    async with gateway, httpx.AsyncClient() as http:
        heartbeat = (
            Heartbeat(settings.healthchecks_url, http) if settings.healthchecks_url else None
        )
        service = TrackerService(
            client=gateway,
            store=store,
            notifier=build_notifier(settings),
            heartbeat=heartbeat,
            settings=settings,
        )
        await service.run_forever(stop)


async def _gateway_line(settings: TrackerSettings) -> str:
    try:
        async with (
            asyncio.timeout(_HEALTH_TIMEOUT_S),
            GatewayClient.from_url(
                settings.gateway_url, token=_token(settings), request_timeout_s=_HEALTH_TIMEOUT_S
            ) as client,
        ):
            health = await client.health()
    except GatewayError, TimeoutError:
        return "gateway: unreachable"
    return f"gateway: {health.status.value} (auth {health.auth.state.value})"


def _status(settings: TrackerSettings, store: Store, *, no_gateway: bool) -> int:
    if not no_gateway:
        _out(asyncio.run(_gateway_line(settings)))
    now = utcnow()
    counts = store.fix_counts()
    devices = store.devices()
    if not devices:
        _out("no devices recorded yet")
    for d in devices:
        fix = store.last_fix(d.id)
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


def _resolve(devices: Sequence[DeviceInfo], query: str) -> DeviceInfo | None:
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


def _history(store: Store, args: argparse.Namespace) -> int:
    device = _resolve(store.devices(), args.device)
    if device is None:
        return _EXIT_USAGE
    since = args.since
    if args.days is not None:
        since = utcnow() - timedelta(days=args.days)
    for fix in store.history(device.id, since=since, limit=args.limit):
        where = (
            f"{fix.latitude:.5f},{fix.longitude:.5f}" if fix.has_coordinates else "no coordinates"
        )
        acc = f"{fix.accuracy_m:.0f}m" if fix.accuracy_m is not None else "-"
        _out(f"{_iso(fix.observed_at)}  {where}  accuracy={acc}  {fix.source}/{fix.status}")
    return 0


def _export(store: Store, args: argparse.Namespace) -> int:
    devices = store.devices()
    device_id: str | None = None
    if args.device is not None:
        device = _resolve(devices, args.device)
        if device is None:
            return _EXIT_USAGE
        device_id = device.id
    names = {d.id: d.name for d in devices}
    rows = [_row(f, names) for f in store.history(device_id, since=args.since, until=args.until)]
    buffer = io.StringIO()
    if args.format == "csv":
        writer = csv.DictWriter(buffer, fieldnames=_EXPORT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    else:
        buffer.write(json.dumps(rows, indent=2) + "\n")
    if args.out == "-":
        sys.stdout.write(buffer.getvalue())
    else:
        with open(args.out, "w", encoding="utf-8", newline="") as fh:
            fh.write(buffer.getvalue())
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    args = _build_parser().parse_args(argv)
    settings = TrackerSettings()
    _setup_logging(settings.log_level)
    if args.command == "run":
        asyncio.run(_run(settings))
        return 0
    store = Store.from_url(settings.database_url)
    match args.command:
        case "status":
            return _status(settings, store, no_gateway=args.no_gateway)
        case "history":
            return _history(store, args)
        case _:
            return _export(store, args)
