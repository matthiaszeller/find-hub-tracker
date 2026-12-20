"""Command line interface: ``findhub-tracker run | status | history | export``."""

import argparse
import asyncio
import logging
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime

from findhub_tracker.app import commands
from findhub_tracker.app.settings import TrackerSettings
from findhub_tracker.app.wiring import build_gateway_client, run_tracker
from findhub_tracker.errors import TrackerError
from findhub_tracker.persistence.database import SessionFactory, open_existing


def _parse_time(text: str) -> datetime:
    """Parse an ISO 8601 timestamp; naive values are taken as UTC."""
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid ISO timestamp: {text!r}") from exc
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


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


async def _status(
    args: argparse.Namespace, settings: TrackerSettings, sessions: SessionFactory
) -> int:
    if args.no_gateway:
        return await commands.status(sessions, None)
    client = build_gateway_client(settings)
    async with client:
        return await commands.status(sessions, client)


async def _read_only(args: argparse.Namespace, settings: TrackerSettings) -> int:
    """Run ``status``, ``history`` or ``export`` against an existing database."""
    async with open_existing(settings.database_url) as sessions:
        match args.command:
            case "status":
                return await _status(args, settings, sessions)
            case "history":
                return await commands.history(sessions, args)
            case _:
                return await commands.export(sessions, args)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    args = _build_parser().parse_args(argv)
    settings = TrackerSettings()
    _setup_logging(settings.log_level)
    try:
        if args.command == "run":
            asyncio.run(run_tracker(settings))
            return 0
        return asyncio.run(_read_only(args, settings))
    except TrackerError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
