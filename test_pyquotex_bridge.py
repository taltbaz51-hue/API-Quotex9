"""Tests for SHIBL browser-only mode. No broker login or order execution."""

import asyncio
import pytest
import quotex_client as qc


@pytest.fixture(autouse=True)
def bridge_off(monkeypatch):
    monkeypatch.delenv("SHIBL_QUOTEX_MODE", raising=False)
    monkeypatch.delenv("SHIBL_ALLOW_REAL", raising=False)


def run(coro):
    return asyncio.run(coro)


def test_server_bridge_is_off_by_default():
    assert qc.bridge_enabled() is False
    assert qc.real_allowed() is False


def test_server_login_stays_disconnected():
    ok, _ = run(qc.connect_account("PRACTICE"))
    assert ok is False
    assert qc.connection_status()["connected"] is False


def test_account_data_is_not_fabricated():
    with pytest.raises(RuntimeError):
        run(qc.get_account())

    with pytest.raises(RuntimeError):
        run(qc.get_assets("STANDARD"))

    with pytest.raises(RuntimeError):
        run(qc.get_candles("EURUSD", 60))


def test_order_execution_is_locked():
    with pytest.raises(RuntimeError):
        run(qc.place_order("EURUSD", "CALL", 5, 60))

    with pytest.raises(RuntimeError):
        run(qc.check_result({"id": "test"}))


def test_server_bridge_is_opt_in(monkeypatch):
    monkeypatch.setenv("SHIBL_QUOTEX_MODE", "pyquotex")
    assert qc.bridge_enabled() is True
    assert qc.real_allowed() is False
