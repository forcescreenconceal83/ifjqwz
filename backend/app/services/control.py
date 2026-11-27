# free signals: https://194-242-56-10.sslip.io/m/gh
"""System control: trading mode, engine state and the kill switch.

PHASE 1 SAFETY GUARANTEES (enforced here, not just in the UI):
  * LIVE mode can never be selected, and the engine can never start in LIVE.
  * There is no order-execution code anywhere in the platform. "RUNNING" only
    means the engine is armed; no strategy or broker module exists yet.
  * The kill switch can be engaged by any authenticated user from any state,
    and can only be released by an admin with an explicit confirmation.

State lives in one `settings` row (key = "system.control") and every change
takes a row lock, so concurrent requests cannot race each other.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, PermissionDeniedError, TradingSafetyError
from app.models import Setting, User, UserRole
from app.schemas.system import ControlState, EngineState, TradingMode
from app.services.audit import record_audit, record_system_event

CONTROL_KEY = "system.control"

# Phase 1: hard-coded, deliberately not configurable.
LIVE_TRADING_AVAILABLE = False
EXECUTION_ENABLED = False

DEFAULT_CONTROL: dict[str, Any] = {
    "trading_mode": TradingMode.PAPER.value,
    "engine_state": EngineState.STOPPED.value,
    "kill_switch_engaged": False,
    "kill_switch_reason": None,
}

_ALLOWED_TRANSITIONS: dict[str, dict[EngineState, set[EngineState]]] = {
    "start": {EngineState.RUNNING: {EngineState.STOPPED, EngineState.PAUSED}},
    "pause": {EngineState.PAUSED: {EngineState.RUNNING}},
    "stop": {EngineState.STOPPED: {EngineState.RUNNING, EngineState.PAUSED}},
}

_OPERATOR_ROLES = {UserRole.ADMIN.value, UserRole.OPERATOR.value}


@dataclass
class RequestMeta:
    ip: str | None = None
    user_agent: str | None = None


def _load(db: Session, *, lock: bool) -> Setting:
    stmt = select(Setting).where(Setting.key == CONTROL_KEY)
    if lock:
        stmt = stmt.with_for_update()
    row = db.scalar(stmt)
    if row is None:
        row = Setting(
            key=CONTROL_KEY,
            value=dict(DEFAULT_CONTROL),
            description="Engine state, trading mode and kill switch",
        )
        db.add(row)
        db.flush()
    # Defensive: if anything ever wrote LIVE into the DB, force it back.
    if row.value.get("trading_mode") == TradingMode.LIVE.value and not LIVE_TRADING_AVAILABLE:
        row.value = {**row.value, "trading_mode": TradingMode.PAPER.value,
                     "engine_state": EngineState.STOPPED.value}
    return row


def _to_state(db: Session, row: Setting) -> ControlState:
    updated_by = None
    if row.updated_by_id is not None:
        u = db.get(User, row.updated_by_id)
        updated_by = u.email if u else None
    v = row.value
    return ControlState(
        trading_mode=TradingMode(v["trading_mode"]),
        engine_state=EngineState(v["engine_state"]),
        kill_switch_engaged=bool(v["kill_switch_engaged"]),
        live_trading_available=LIVE_TRADING_AVAILABLE,
        execution_enabled=EXECUTION_ENABLED,
        updated_at=row.updated_at,
        updated_by=updated_by,
    )


def _save(db: Session, row: Setting, new_value: dict[str, Any], user: User) -> None:
    # Reassign (not mutate) so SQLAlchemy detects the JSONB change.
    row.value = new_value
    row.updated_by_id = user.id
    row.updated_at = datetime.now(UTC)


def _require_operator(user: User) -> None:
    if user.role not in _OPERATOR_ROLES:
        raise PermissionDeniedError("Operator or admin role required")


def get_state(db: Session) -> ControlState:
    row = _load(db, lock=False)
    if db.new or db.dirty:  # first run created the row, or LIVE was corrected
        db.commit()
    return _to_state(db, row)


def set_mode(db: Session, user: User, mode: TradingMode, meta: RequestMeta) -> ControlState:
    _require_operator(user)
    if mode == TradingMode.LIVE:
        record_audit(db, action="control.mode_rejected", user_id=user.id, entity_type="control",
                     details={"requested": mode.value, "reason": "live_disabled_phase1"},
                     ip_address=meta.ip, user_agent=meta.user_agent)
        db.commit()
        raise TradingSafetyError("LIVE trading is disabled in this phase and cannot be selected")
    row = _load(db, lock=True)
    v = row.value
    if v["kill_switch_engaged"]:
        raise TradingSafetyError("Kill switch is engaged; reset it before changing mode")
    if v["engine_state"] != EngineState.STOPPED.value:
        raise ConflictError("Stop the engine before changing trading mode")
    previous = v["trading_mode"]
    _save(db, row, {**v, "trading_mode": mode.value}, user)
    record_audit(db, action="control.mode_changed", user_id=user.id, entity_type="control",
                 details={"from": previous, "to": mode.value},
                 ip_address=meta.ip, user_agent=meta.user_agent)
    db.commit()
    return _to_state(db, row)


def transition(db: Session, user: User, action: str, meta: RequestMeta) -> ControlState:
    """Apply start / pause / stop."""
    _require_operator(user)
    (target, sources), = _ALLOWED_TRANSITIONS[action].items()
    row = _load(db, lock=True)
    v = row.value
    if v["kill_switch_engaged"]:
        raise TradingSafetyError("Kill switch is engaged; an admin must reset it first")
    if action == "start" and v["trading_mode"] == TradingMode.LIVE.value:
        raise TradingSafetyError("Cannot start in LIVE mode in this phase")
    current = EngineState(v["engine_state"])
    if current not in sources:
        raise ConflictError(f"Cannot {action} while engine is {current.value}")
    _save(db, row, {**v, "engine_state": target.value}, user)
    record_audit(db, action=f"control.{action}", user_id=user.id, entity_type="control",
                 details={"from": current.value, "to": target.value, "mode": v["trading_mode"]},
                 ip_address=meta.ip, user_agent=meta.user_agent)
    record_system_event(db, level="INFO", source="control",
                        message=f"Engine {current.value} -> {target.value}",
                        context={"user_id": user.id, "mode": v["trading_mode"]})
    db.commit()
    return _to_state(db, row)


def engage_kill_switch(db: Session, user: User, reason: str, meta: RequestMeta) -> ControlState:
    """Any authenticated user may halt the system, from any state."""
    row = _load(db, lock=True)
    v = row.value
    previous = v["engine_state"]
    _save(db, row, {**v, "engine_state": EngineState.HALTED.value,
                    "kill_switch_engaged": True, "kill_switch_reason": reason}, user)
    record_audit(db, action="control.kill_switch_engaged", user_id=user.id, entity_type="control",
                 details={"from": previous, "reason": reason},
                 ip_address=meta.ip, user_agent=meta.user_agent)
    record_system_event(db, level="CRITICAL", source="control", message="Kill switch engaged",
                        context={"user_id": user.id, "reason": reason, "from": previous})
    db.commit()
    return _to_state(db, row)


def reset_kill_switch(db: Session, user: User, confirm: str, meta: RequestMeta) -> ControlState:
    if user.role != UserRole.ADMIN.value:
        raise PermissionDeniedError("Only an admin can reset the kill switch")
    if confirm != "RESET":
        raise TradingSafetyError('Confirmation text must be exactly "RESET"')
    row = _load(db, lock=True)
    v = row.value
    if not v["kill_switch_engaged"]:
        raise ConflictError("Kill switch is not engaged")
    _save(db, row, {**v, "engine_state": EngineState.STOPPED.value,
                    "kill_switch_engaged": False, "kill_switch_reason": None}, user)
    record_audit(db, action="control.kill_switch_reset", user_id=user.id, entity_type="control",
                 ip_address=meta.ip, user_agent=meta.user_agent)
    record_system_event(db, level="WARNING", source="control", message="Kill switch reset",
                        context={"user_id": user.id})
    db.commit()
    return _to_state(db, row)
