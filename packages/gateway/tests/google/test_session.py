"""``read_auth_state`` and the ``GoogleSession`` lifecycle (no network)."""

import json
from pathlib import Path
from typing import Any

import pytest
from findhub_contract import AuthState
from findhub_gateway.google.bootstrap import fork_module
from findhub_gateway.google.session import GoogleSession, read_auth_state


@pytest.fixture(autouse=True)
def _fresh_registry(monkeypatch: pytest.MonkeyPatch, fork: Any) -> None:
    token_cache = fork_module("Auth.token_cache")
    monkeypatch.setattr(token_cache, "_INSTANCES", {}, raising=False)
    monkeypatch.setitem(token_cache._STATE, "default_entry_id", None)


def _write(tmp_path: Path, content: object) -> Path:
    path = tmp_path / "secrets.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    return path


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ({}, AuthState.MISSING),
        ([1, 2], AuthState.MISSING),
        ("not json", AuthState.MISSING),
        ({"shared_key": "k"}, AuthState.MISSING),
        ({"aas_token": "  ", "oauth_token": "", "shared_key": "k"}, AuthState.MISSING),
        ({"aas_token": "a"}, AuthState.INCOMPLETE),
        ({"oauth_token": "o", "shared_key": "  "}, AuthState.INCOMPLETE),
        ({"aas_token": "a", "shared_key": "k"}, AuthState.OK),
        ({"oauth_token": "o", "shared_key": "k"}, AuthState.OK),
    ],
)
def test_read_auth_state(tmp_path: Path, content: object, expected: AuthState) -> None:
    assert read_auth_state(_write(tmp_path, content)) is expected


def test_read_auth_state_no_file(tmp_path: Path) -> None:
    assert read_auth_state(tmp_path / "absent.json") is AuthState.MISSING


async def test_open_close_and_overrides(tmp_path: Path) -> None:
    path = _write(tmp_path, {"aas_token": "a", "shared_key": "k", "username": "u@example.com"})
    session = GoogleSession(path)
    await session.open()
    try:
        assert not session.http.closed
        assert session.auth_state() is AuthState.OK
        assert await session.cache.get("aas_token") == "a"
        session.mark_incomplete()
        assert session.auth_state() is AuthState.INCOMPLETE
        session.mark_revoked()
        assert session.auth_state() is AuthState.REVOKED
    finally:
        await session.close()
    assert session.http.closed
    await session.close()  # idempotent


async def test_open_clears_stale_adm_token(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        {
            "aas_token": "a",
            "shared_key": "k",
            "username": "U@Example.com",
            "adm_token_u@example.com": "old",
        },
    )
    session = GoogleSession(path)
    await session.open()
    try:
        assert await session.cache.get("adm_token_u@example.com") is None
    finally:
        await session.close()
