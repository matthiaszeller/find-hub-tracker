"""Pure mapping from the fork's row dictionaries to contract models; no fork imports."""

import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from findhub_contract import Device, LocationReport, ReportSource, ReportStatus

_STATUSES = {
    ReportStatus.SEMANTIC,
    ReportStatus.LAST_KNOWN,
    ReportStatus.CROWDSOURCED,
    ReportStatus.AGGREGATED,
}


def _text(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _epoch(value: object) -> datetime | None:
    seconds = _number(value)
    if seconds is None or seconds <= 0:
        return None
    try:
        return datetime.fromtimestamp(seconds, UTC)
    except OverflowError, OSError, ValueError:
        return None


def type_name(pb2: Any, value: object) -> str | None:
    """``SpotDeviceType`` name for a row's ``device_type`` number, or ``None`` if unknown."""
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    try:
        return str(pb2.SpotDeviceType.Name(value))
    except ValueError:
        return None


def device_from_row(row: Mapping[str, Any], type_name: str | None) -> Device | None:
    """Map a fork device row to a ``Device``.

    Args:
        row: Row from ``get_devices_with_location``.
        type_name: ``SpotDeviceType`` name of the row's ``device_type``, or ``None``.

    Returns:
        The device, or ``None`` if the row has no id.
    """
    device_id = _text(row.get("id"))
    if device_id is None:
        return None
    kind = (type_name or "").removeprefix("DEVICE_TYPE_").lower() or "unknown"
    return Device(
        id=device_id,
        name=_text(row.get("name")) or _text(row.get("name_from_model")) or device_id,
        type=kind,
        manufacturer=_text(row.get("manufacturer")),
        model=_text(row.get("model")),
        image_url=_text(row.get("image_url")),
        paired_at=_epoch(row.get("pair_date")),
    )


def report_from_row(row: Mapping[str, Any]) -> LocationReport | None:
    """Map a fork location row to a ``LocationReport``; ``None`` if the row is no report."""
    if row.get("metadata_only"):
        return None
    observed_at = _epoch(row.get("last_seen"))
    if observed_at is None:
        return None
    raw_status = row.get("status")
    status = ReportStatus.UNKNOWN
    if isinstance(raw_status, str):
        candidate = ReportStatus(raw_status.strip().lower())
        if candidate in _STATUSES:
            status = candidate
    accuracy = _number(row.get("accuracy"))
    return LocationReport(
        observed_at=observed_at,
        latitude=_number(row.get("latitude")),
        longitude=_number(row.get("longitude")),
        altitude_m=_number(row.get("altitude")),
        accuracy_m=accuracy if accuracy else None,
        source=ReportSource.OWN if row.get("is_own_report") else ReportSource.NETWORK,
        status=status,
        semantic_label=_text(row.get("semantic_name")),
        battery_pct=None,
    )
