# free signals: https://194-242-56-10.sslip.io/m/gh
"""Engine control and trading-safety rules (LIVE locked, kill switch)."""

from __future__ import annotations

from sqlalchemy import select

from app.models import AuditLog
from tests.conftest import login

BASE = "/api/v1/system/control"


def test_default_state_is_safe(client, viewer_creds) -> None:
    h = login(client, viewer_creds)
    s = client.get(BASE, headers=h).json()
    assert s["trading_mode"] == "PAPER"
    assert s["engine_state"] == "STOPPED"
    assert s["kill_switch_engaged"] is False
    assert s["live_trading_available"] is False


def test_live_mode_cannot_be_selected(client, db, admin_creds) -> None:
    h = login(client, admin_creds)
    r = client.post(f"{BASE}/mode", json={"mode": "LIVE"}, headers=h)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "trading_safety_violation"
    assert client.get(BASE, headers=h).json()["trading_mode"] == "PAPER"
    actions = [a.action for a in db.scalars(select(AuditLog))]
    assert "control.mode_rejected" in actions


def test_mode_switch_between_paper_and_backtest(client, operator_creds) -> None:
    h = login(client, operator_creds)
    r = client.post(f"{BASE}/mode", json={"mode": "BACKTEST"}, headers=h)
    assert r.status_code == 200
    assert r.json()["trading_mode"] == "BACKTEST"


def test_start_pause_stop_lifecycle(client, operator_creds) -> None:
    h = login(client, operator_creds)
    assert client.post(f"{BASE}/start", headers=h).json()["engine_state"] == "RUNNING"
    assert client.post(f"{BASE}/pause", headers=h).json()["engine_state"] == "PAUSED"
    assert client.post(f"{BASE}/start", headers=h).json()["engine_state"] == "RUNNING"
    assert client.post(f"{BASE}/stop", headers=h).json()["engine_state"] == "STOPPED"


def test_invalid_transition_conflicts(client, operator_creds) -> None:
    h = login(client, operator_creds)
    assert client.post(f"{BASE}/pause", headers=h).status_code == 409


def test_cannot_change_mode_while_running(client, operator_creds) -> None:
    h = login(client, operator_creds)
    client.post(f"{BASE}/start", headers=h)
    r = client.post(f"{BASE}/mode", json={"mode": "BACKTEST"}, headers=h)
    assert r.status_code == 409


def test_viewer_cannot_start(client, viewer_creds) -> None:
    h = login(client, viewer_creds)
    assert client.post(f"{BASE}/start", headers=h).status_code == 403


def test_any_user_can_engage_kill_switch(client, operator_creds, viewer_creds) -> None:
    op = login(client, operator_creds)
    client.post(f"{BASE}/start", headers=op)
    v = login(client, viewer_creds)
    r = client.post(f"{BASE}/kill-switch", json={"reason": "test halt"}, headers=v)
    assert r.status_code == 200
    assert r.json()["engine_state"] == "HALTED"
    assert r.json()["kill_switch_engaged"] is True


def test_kill_switch_blocks_everything_until_admin_reset(
    client, operator_creds, admin_creds
) -> None:
    op = login(client, operator_creds)
    client.post(f"{BASE}/kill-switch", json={"reason": "drill"}, headers=op)
    assert client.post(f"{BASE}/start", headers=op).status_code == 403
    assert client.post(f"{BASE}/mode", json={"mode": "BACKTEST"}, headers=op).status_code == 403
    # Operator may not reset.
    assert client.post(f"{BASE}/kill-switch/reset", json={"confirm": "RESET"},
                       headers=op).status_code == 403
    ad = login(client, admin_creds)
    # Wrong confirmation text is refused.
    assert client.post(f"{BASE}/kill-switch/reset", json={"confirm": "yes"},
                       headers=ad).status_code == 403
    r = client.post(f"{BASE}/kill-switch/reset", json={"confirm": "RESET"}, headers=ad)
    assert r.status_code == 200
    assert r.json()["engine_state"] == "STOPPED"
    assert r.json()["kill_switch_engaged"] is False


def test_control_actions_are_audited(client, db, operator_creds) -> None:
    h = login(client, operator_creds)
    client.post(f"{BASE}/start", headers=h)
    client.post(f"{BASE}/kill-switch", json={"reason": "audit check"}, headers=h)
    actions = [a.action for a in db.scalars(select(AuditLog))]
    assert "control.start" in actions
    assert "control.kill_switch_engaged" in actions
