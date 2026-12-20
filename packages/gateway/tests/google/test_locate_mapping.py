"""``report_from_row`` and ``GoogleBackend.locate`` with the fork's locate call faked."""

import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from findhub_contract import ProblemCode, ReportSource, ReportStatus

from findhub_gateway.app.settings import GatewaySettings
from findhub_gateway.errors import ProblemError
from findhub_gateway.google.backend import GoogleBackend
from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.mapping import report_from_row

from .conftest import FakeReceiver

_T = 1_700_000_000
_WHEN = datetime.fromtimestamp(_T, UTC)


def test_report_from_row_full() -> None:
    report = report_from_row(
        {
            "latitude": 48.1,
            "longitude": 11.5,
            "altitude": 520.0,
            "accuracy": 12.5,
            "last_seen": _T,
            "status": "CROWDSOURCED",
            "is_own_report": False,
            "semantic_name": None,
        }
    )
    assert report is not None
    assert report.observed_at == _WHEN
    assert (report.latitude, report.longitude) == (48.1, 11.5)
    assert (report.altitude_m, report.accuracy_m) == (520.0, 12.5)
    assert report.source is ReportSource.NETWORK
    assert report.status is ReportStatus.CROWDSOURCED
    assert report.battery_pct is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("SEMANTIC", ReportStatus.SEMANTIC),
        ("LAST_KNOWN", ReportStatus.LAST_KNOWN),
        ("CROWDSOURCED", ReportStatus.CROWDSOURCED),
        ("AGGREGATED", ReportStatus.AGGREGATED),
        ("SOMETHING_NEW", ReportStatus.UNKNOWN),
        ("", ReportStatus.UNKNOWN),
        (None, ReportStatus.UNKNOWN),
        (7, ReportStatus.UNKNOWN),
    ],
)
def test_report_status(raw: object, expected: ReportStatus) -> None:
    report = report_from_row({"last_seen": _T, "latitude": 1.0, "longitude": 2.0, "status": raw})
    assert report is not None
    assert report.status is expected


def test_report_semantic_row_with_null_coordinates() -> None:
    report = report_from_row(
        {
            "last_seen": _T,
            "latitude": None,
            "longitude": None,
            "status": "SEMANTIC",
            "semantic_name": "Home",
            "is_own_report": True,
            "accuracy": 0,
        }
    )
    assert report is not None
    assert (report.latitude, report.longitude) == (None, None)
    assert report.semantic_label == "Home"
    assert report.source is ReportSource.OWN
    assert report.accuracy_m is None


@pytest.mark.parametrize(
    "row",
    [
        {"metadata_only": True, "last_seen": _T},
        {"latitude": 1.0, "longitude": 2.0},
        {"last_seen": None},
        {"last_seen": "soon"},
    ],
)
def test_report_skips_non_reports(row: dict[str, Any]) -> None:
    assert report_from_row(row) is None


@pytest.fixture
async def backend(tmp_path: Path, fork: Any, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    token_cache = fork_module("Auth.token_cache")
    monkeypatch.setattr(token_cache, "_INSTANCES", {}, raising=False)
    monkeypatch.setitem(token_cache._STATE, "default_entry_id", None)
    path = tmp_path / "secrets.json"
    path.write_text('{"aas_token": "a", "shared_key": "k"}')
    backend = GoogleBackend(GatewaySettings(secrets_path=path))
    await backend.start()
    yield backend
    await backend.stop()


def _patch_fork(monkeypatch: pytest.MonkeyPatch, fn: Any) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []

    async def fake(device_id: str, name: str, **kwargs: Any) -> list[dict[str, Any]]:
        calls.append((device_id, name, kwargs))
        return await fn(device_id)  # type: ignore[no-any-return]

    module = fork_module("NovaApi.ExecuteAction.LocateTracker.location_request")
    monkeypatch.setattr(module, "get_location_data_for_device", fake)
    return calls


async def test_locate_maps_rows(backend: GoogleBackend, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        {"last_seen": _T, "latitude": 1.0, "longitude": 2.0, "status": "LAST_KNOWN"},
        {"metadata_only": True, "last_seen": _T},
        {"last_seen": _T, "latitude": None, "longitude": None, "status": "SEMANTIC"},
    ]

    async def answer(_: str) -> list[dict[str, Any]]:
        return rows

    calls = _patch_fork(monkeypatch, answer)
    reports = await backend.locate("d1", "Keys")
    assert [r.status for r in reports] == [ReportStatus.LAST_KNOWN, ReportStatus.SEMANTIC]
    assert calls[0][:2] == ("d1", "Keys")
    assert calls[0][2]["namespace"] == ""


async def test_locate_empty_without_push_is_timeout(
    backend: GoogleBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def answer(_: str) -> list[dict[str, Any]]:
        return []

    _patch_fork(monkeypatch, answer)
    with pytest.raises(ProblemError) as err:
        await backend.locate("d1", "Keys")
    assert err.value.code is ProblemCode.LOCATE_TIMEOUT


async def test_locate_empty_with_push_is_empty(
    backend: GoogleBackend, monkeypatch: pytest.MonkeyPatch, fake_receiver: FakeReceiver
) -> None:
    proxy = backend.push_channel().proxy  # type: ignore[union-attr]

    async def answer(device_id: str) -> list[dict[str, Any]]:
        await proxy.async_register_for_location_updates(device_id, lambda *_: None)
        thread = threading.Thread(
            target=fake_receiver.callbacks[device_id], args=(device_id, "payload")
        )
        thread.start()
        thread.join()
        return []

    _patch_fork(monkeypatch, answer)
    assert await backend.locate("d1", "Keys") == []
    # A later locate starts afresh: no push seen this time.

    async def silent(_: str) -> list[dict[str, Any]]:
        return []

    _patch_fork(monkeypatch, silent)
    with pytest.raises(ProblemError) as err:
        await backend.locate("d1", "Keys")
    assert err.value.code is ProblemCode.LOCATE_TIMEOUT


async def test_locate_without_credentials(tmp_path: Path) -> None:
    backend = GoogleBackend(GatewaySettings(secrets_path=tmp_path / "none.json"))
    await backend.start()
    assert backend.push_channel() is None
    with pytest.raises(ProblemError) as err:
        await backend.locate("d1", "Keys")
    assert err.value.code is ProblemCode.AUTH_REQUIRED


async def test_locate_before_channel_start_is_auth_required(
    tmp_path: Path, fork: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "secrets.json"
    path.write_text('{"aas_token": "a", "shared_key": "k"}')
    backend = GoogleBackend(GatewaySettings(secrets_path=path))
    assert backend.push_channel() is None
    with pytest.raises(ProblemError) as err:
        await backend.locate("d1", "Keys")
    assert err.value.code is ProblemCode.AUTH_REQUIRED
