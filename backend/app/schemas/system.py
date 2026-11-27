from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class TradingMode(StrEnum):
    BACKTEST = "BACKTEST"
    PAPER = "PAPER"
    LIVE = "LIVE"


class EngineState(StrEnum):
    STOPPED = "STOPPED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    HALTED = "HALTED"  # kill switch engaged; requires explicit reset


class ComponentStatus(StrEnum):
    OK = "OK"
    DEGRADED = "DEGRADED"
    DOWN = "DOWN"
    IDLE = "IDLE"  # configured, no activity yet
    NOT_CONFIGURED = "NOT_CONFIGURED"  # integration not built yet (Phase 1 placeholders)


class ComponentHealth(BaseModel):
    name: str
    status: ComponentStatus
    detail: str | None = None
    latency_ms: float | None = None


class HealthResponse(BaseModel):
    status: ComponentStatus
    version: str
    environment: str
    timestamp: datetime
    components: list[ComponentHealth]


class ControlState(BaseModel):
    trading_mode: TradingMode
    engine_state: EngineState
    kill_switch_engaged: bool
    live_trading_available: bool = Field(
        description="Always false in Phase 1: LIVE mode cannot be selected or executed."
    )
    execution_enabled: bool = Field(
        description="Always false in Phase 1: no order execution exists."
    )
    updated_at: datetime | None
    updated_by: str | None


class SystemStatus(BaseModel):
    control: ControlState
    health: HealthResponse


class SetModeRequest(BaseModel):
    mode: TradingMode


class KillSwitchRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class KillSwitchResetRequest(BaseModel):
    confirm: str = Field(description='Must be exactly "RESET" to release the kill switch.')
