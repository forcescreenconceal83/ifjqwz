# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, Meta, require_roles
from app.models import AuditLog, SystemLog, UserRole
from app.monitoring.health import full_health
from app.schemas.logs import AuditLogOut, SystemLogOut
from app.schemas.system import (
    ControlState,
    KillSwitchRequest,
    KillSwitchResetRequest,
    SetModeRequest,
    SystemStatus,
)
from app.services import control

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/status", response_model=SystemStatus)
def system_status(_: CurrentUser, db: DbSession) -> SystemStatus:
    return SystemStatus(control=control.get_state(db), health=full_health())


@router.get("/control", response_model=ControlState)
def get_control(_: CurrentUser, db: DbSession) -> ControlState:
    return control.get_state(db)


@router.post("/control/mode", response_model=ControlState)
def set_mode(body: SetModeRequest, user: CurrentUser, db: DbSession, meta: Meta) -> ControlState:
    return control.set_mode(db, user, body.mode, meta)


@router.post("/control/start", response_model=ControlState)
def start(user: CurrentUser, db: DbSession, meta: Meta) -> ControlState:
    """Arm the engine. Phase 1 has no strategy or execution modules, so nothing trades."""
    return control.transition(db, user, "start", meta)


@router.post("/control/pause", response_model=ControlState)
def pause(user: CurrentUser, db: DbSession, meta: Meta) -> ControlState:
    return control.transition(db, user, "pause", meta)


@router.post("/control/stop", response_model=ControlState)
def stop(user: CurrentUser, db: DbSession, meta: Meta) -> ControlState:
    return control.transition(db, user, "stop", meta)


@router.post("/control/kill-switch", response_model=ControlState)
def kill_switch(
    body: KillSwitchRequest, user: CurrentUser, db: DbSession, meta: Meta
) -> ControlState:
    """Halt everything. Any authenticated user may do this, from any state."""
    return control.engage_kill_switch(db, user, body.reason, meta)


@router.post("/control/kill-switch/reset", response_model=ControlState)
def reset_kill_switch(
    body: KillSwitchResetRequest, user: CurrentUser, db: DbSession, meta: Meta
) -> ControlState:
    return control.reset_kill_switch(db, user, body.confirm, meta)


@router.get(
    "/audit-logs",
    response_model=list[AuditLogOut],
    dependencies=[Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR))],
)
def audit_logs(db: DbSession, limit: int = Query(50, ge=1, le=500)) -> list[AuditLog]:
    return list(db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)))


@router.get(
    "/logs",
    response_model=list[SystemLogOut],
    dependencies=[Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR))],
)
def system_logs(db: DbSession, limit: int = Query(50, ge=1, le=500)) -> list[SystemLog]:
    return list(db.scalars(select(SystemLog).order_by(SystemLog.id.desc()).limit(limit)))
