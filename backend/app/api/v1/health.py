from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.monitoring.health import full_health
from app.schemas.system import ComponentStatus, HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health(response: Response) -> HealthResponse:
    """Readiness: 503 only when the platform is DOWN (database unreachable).
    A DEGRADED integration (e.g. market data) still returns 200."""
    result = full_health()
    if result.status == ComponentStatus.DOWN:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result
