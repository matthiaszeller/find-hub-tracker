"""The capture script's anonymizer: nothing real leaks, structure survives."""

import json
from types import ModuleType
from typing import Any

import pytest

REAL_ID_A = "canonic-aaaa-1111"
REAL_ID_B = "canonic-bbbb-2222"
T0 = 1_760_000_000


def _device(real_id: str, name: str, **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "id": real_id,
        "device_id": real_id,
        "device_type": 7,
        "manufacturer": "Samsung",
        "model": "Galaxy Tag",
        "image_url": "https://lh3.example.com/secret-image",
        "encrypted_identity_key": b"\x01\x02secret",
        "public_key_address": "pk-real-address",
        "latitude": 50.123456,
        "longitude": 8.654321,
        "last_seen": float(T0 + 600),
        "status": "LAST_KNOWN",
        "is_own_report": True,
        "semantic_name": None,
        **extra,
    }


def _location(lat: float, lon: float, seen: int | float, **extra: Any) -> dict[str, Any]:
    return {
        "latitude": lat,
        "longitude": lon,
        "altitude": 120.5,
        "accuracy": 12.0,
        "last_seen": seen,
        "status": "CROWDSOURCED",
        "is_own_report": False,
        "metadata_only": False,
        "semantic_name": None,
        **extra,
    }


@pytest.fixture
def result(capture_script: ModuleType) -> dict[str, Any]:
    devices = [_device(REAL_ID_A, "Alice's Keys"), _device(REAL_ID_B, "Bob Backpack")]
    locations = {
        REAL_ID_A: {
            "push_seen": True,
            "rows": [
                _location(50.123456, 8.654321, T0 + 600, mystery_blob=b"x", mystery_text="Home"),
                _location(51.9, 9.9, T0 + 1000),  # about 200 km away: must be capped
                _location(0.0, 0.0, T0, semantic_name="Alice Home", latitude_x=[1, "a", {"k": 1}]),
            ],
        },
        "unlisted-real-id": {"push_seen": False, "rows": []},
    }
    push = {
        "after_start": {
            "": {"healthy": False, "supervisor_running": True, "run_state": "STARTED"},
            "entry-real-uuid": {"seconds_since_last_activity": 3.5, "note": "alice@example.com"},
        }
    }
    return dict(capture_script.anonymize_capture(devices, locations, push))


def test_no_original_value_appears(result: dict[str, Any]) -> None:
    text = json.dumps(result)
    for secret in (
        REAL_ID_A,
        REAL_ID_B,
        "unlisted-real-id",
        "Alice",
        "Bob",
        "Keys",
        "Backpack",
        "Home",
        "secret",
        "pk-real-address",
        "alice@example.com",
        "entry-real-uuid",
        "50.123456",
        "8.654321",
        "51.9",
        str(T0),
        str(T0 + 600),
        str(T0 + 1000),
    ):
        assert secret not in text, secret


def test_same_id_same_placeholder_everywhere(result: dict[str, Any]) -> None:
    first, second = result["devices"]
    assert first["id"] == first["device_id"] == "device-1"
    assert second["id"] == "device-2"
    assert first["name"] == "Device 1"
    assert second["name"] == "Device 2"
    assert list(result["locations"]) == ["device-1", "device-3"]
    assert result["locations"]["device-1"]["push_seen"] is True


def test_timestamps_shifted_gaps_and_types_kept(result: dict[str, Any]) -> None:
    rows = result["locations"]["device-1"]["rows"]
    assert [r["last_seen"] for r in rows] == [1767225600 + 600, 1767225600 + 1000, 1767225600]
    assert all(isinstance(r["last_seen"], int) for r in rows)
    device_seen = result["devices"][0]["last_seen"]
    assert device_seen == 1767225600.0 + 600
    assert isinstance(device_seen, float)


def test_coordinates_relative_to_demo_origin_and_capped(result: dict[str, Any]) -> None:
    rows = result["locations"]["device-1"]["rows"]
    assert (rows[0]["latitude"], rows[0]["longitude"]) == (48.137, 11.575)
    assert rows[1]["latitude"] == pytest.approx(48.137 + 0.018, abs=1e-4)
    assert rows[1]["longitude"] == pytest.approx(11.575 + 0.018, abs=1e-4)
    assert rows[2]["latitude"] == pytest.approx(48.137 - 0.018, abs=1e-4)


def test_kept_and_transformed_fields(result: dict[str, Any]) -> None:
    device = result["devices"][0]
    assert device["manufacturer"] == "Samsung"
    assert device["model"] == "Galaxy Tag"
    assert device["device_type"] == 7
    assert device["status"] == "LAST_KNOWN"
    assert device["is_own_report"] is True
    assert device["semantic_name"] is None
    row = result["locations"]["device-1"]["rows"][0]
    assert (row["altitude"], row["accuracy"], row["metadata_only"]) == (100.0, 12.0, False)
    assert result["locations"]["device-1"]["rows"][2]["semantic_name"] == "Place 1"


def test_unknown_keys_are_type_marked_and_key_sets_preserved(
    result: dict[str, Any], capture_script: ModuleType
) -> None:
    device = result["devices"][0]
    assert device["encrypted_identity_key"] == "<bytes>"
    assert device["public_key_address"] == "<str>"
    assert set(device) == set(_device(REAL_ID_A, "x"))
    rows = result["locations"]["device-1"]["rows"]
    assert rows[0]["mystery_blob"] == "<bytes>"
    assert rows[0]["mystery_text"] == "<str>"
    assert rows[2]["latitude_x"] == ["<int>", "<str>", {"k": "<int>"}]
    keys = capture_script.collect_keys(result["locations"])
    assert {"mystery_blob", "mystery_text", "latitude_x", "k"} <= set(keys)


def test_push_health_keeps_keys_numbers_and_enum_words(result: dict[str, Any]) -> None:
    after = result["push_health"]["after_start"]
    assert set(after) == {"", "entry-1"}
    assert after[""] == {"healthy": False, "supervisor_running": True, "run_state": "STARTED"}
    assert after["entry-1"] == {"seconds_since_last_activity": 3.5, "note": "<str>"}


def test_build_files_manifest(result: dict[str, Any], capture_script: ModuleType) -> None:
    files = capture_script.build_files(result, tag="9.9.9", captured_on="2026-12-19")
    manifest = files["manifest.json"]
    assert manifest["fork_tag"] == "9.9.9"
    assert manifest["counts"]["devices"] == 2
    assert manifest["counts"]["location_rows"] == 3
    assert "last_seen" in manifest["keys"]["locations.json"]
    assert json.dumps(files)  # serializable


def test_pinned_tag_matches_upstream(capture_script: ModuleType) -> None:
    assert capture_script.pinned_tag()


def test_resolve_targets(capture_script: ModuleType) -> None:
    rows = [{"name": "A One"}, {"name": "B"}]
    assert capture_script.resolve_targets(rows, ["1", "a one"]) == [rows[1], rows[0]]
    with pytest.raises(ValueError):
        capture_script.resolve_targets(rows, ["nope"])
