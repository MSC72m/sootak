"""Health endpoints: liveness (static) + readiness (dependency probe).

* ``GET /health/live`` — liveness: the process is up and serving. Static, cheap,
  safe for a fast liveness gate.
* ``GET /health`` / ``GET /health/ready`` — readiness: actually probes Postgres,
  RabbitMQ, S3 (and Redis when enabled). Returns HTTP 503 with a per-dependency
  breakdown when any critical dependency is down so orchestrators can gate
  rollouts (Req 11 / audit G2).
"""

from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, Response

from sootak.app.api.readiness import ReadinessProbe, build_default_probe


router = APIRouter(tags=["health"])


@lru_cache(maxsize=1)
def get_readiness_probe() -> ReadinessProbe:
    """Provide the shared readiness probe (overridable in tests via DI)."""
    return build_default_probe()


@router.get("/health/live")
async def liveness() -> dict[str, str]:
    """Liveness probe: the process is running. No dependency checks."""
    return {"status": "ok"}


@router.get("/health")
@router.get("/health/ready")
async def readiness(
    response: Response,
    probe: Annotated[ReadinessProbe, Depends(get_readiness_probe)],
) -> dict[str, object]:
    """Readiness probe: verify critical dependencies are reachable."""
    report = await probe.run()
    if not report.healthy:
        response.status_code = 503
    return report.to_dict()
