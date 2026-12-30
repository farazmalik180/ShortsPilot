"""Private FastAPI status, audit, and kill-switch control API (localhost / bearer-auth only)."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from models.config import Settings, get_settings
from models.db import AuditLogRecord, RunRecord, create_db_engine, get_session, init_db
from tools.safety import BufferManager, CircuitBreakerManager

_BEARER = HTTPBearer(auto_error=False)
_BEARER_DEP = Depends(_BEARER)


class KillSwitchRequest(BaseModel):
    """Operator request payload for kill-switch or breaker operations."""

    reason: str = Field(default="Operator action", min_length=3, max_length=300)
    actor: str = Field(default="operator", min_length=2, max_length=64)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the private FastAPI control application."""
    cfg = settings or get_settings()
    engine = init_db(create_db_engine(cfg.DATABASE_URL))

    app = FastAPI(
        title="ShortsPilot Private Control API",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
    )

    def require_auth(
        credentials: HTTPAuthorizationCredentials | None = _BEARER_DEP,
    ) -> str:
        expected = cfg.API_BEARER_TOKEN.get_secret_value()
        if credentials is None or not hmac.compare_digest(credentials.credentials, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing bearer token",
            )
        return "authenticated_operator"

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "mode": cfg.MODE.value}

    @app.get("/status")
    def get_status(_actor: str = Depends(require_auth)) -> dict[str, Any]:
        with get_session(engine) as session:
            cb = CircuitBreakerManager(session)
            blocked, reasons = cb.is_blocked()
            buf = BufferManager(session)
            runs = session.scalars(
                select(RunRecord).order_by(desc(RunRecord.started_at)).limit(10)
            ).all()
            return {
                "mode": cfg.MODE.value,
                "timezone": cfg.TIMEZONE,
                "blocked": blocked,
                "block_reasons": reasons,
                "buffer_depth": buf.count_buffered(),
                "circuit_breakers": cb.list_states(),
                "recent_runs": [
                    {
                        "id": r.id,
                        "run_date": r.run_date,
                        "status": r.status,
                        "tokens_used": r.tokens_used,
                        "estimated_cost_usd": r.estimated_cost_usd,
                    }
                    for r in runs
                ],
            }

    @app.get("/audit")
    def get_audit(limit: int = 25, _actor: str = Depends(require_auth)) -> list[dict[str, Any]]:
        safe_limit = max(1, min(100, limit))
        with get_session(engine) as session:
            rows = session.scalars(
                select(AuditLogRecord).order_by(desc(AuditLogRecord.id)).limit(safe_limit)
            ).all()
            return [
                {
                    "id": r.id,
                    "run_id": r.run_id,
                    "agent_name": r.agent_name,
                    "action": r.action,
                    "input_hash": r.input_hash,
                    "output_summary": r.output_summary,
                    "tokens": r.tokens,
                    "cost_usd": r.cost_usd,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]

    @app.post("/kill-switch/engage")
    def engage_kill_switch(
        payload: KillSwitchRequest,
        _actor: str = Depends(require_auth),
    ) -> dict[str, Any]:
        with get_session(engine) as session:
            rec = CircuitBreakerManager(session).trip("global_kill_switch", payload.reason)
            return {"name": rec.name, "tripped": rec.tripped, "reason": rec.reason}

    @app.post("/kill-switch/release")
    def release_kill_switch(
        payload: KillSwitchRequest,
        _actor: str = Depends(require_auth),
    ) -> dict[str, Any]:
        with get_session(engine) as session:
            rec = CircuitBreakerManager(session).reset("global_kill_switch", payload.actor)
            return {"name": rec.name, "tripped": rec.tripped, "reset_by": rec.reset_by}

    @app.post("/breakers/{breaker_name}/reset")
    def reset_breaker(
        breaker_name: str,
        payload: KillSwitchRequest,
        _actor: str = Depends(require_auth),
    ) -> dict[str, Any]:
        with get_session(engine) as session:
            try:
                rec = CircuitBreakerManager(session).reset(breaker_name, payload.actor)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {"name": rec.name, "tripped": rec.tripped, "reset_by": rec.reset_by}

    return app


def run_server() -> None:
    """Run the private control API bound strictly to API_HOST (default 127.0.0.1)."""
    import uvicorn

    cfg = get_settings()
    uvicorn.run(create_app(cfg), host=cfg.API_HOST, port=cfg.API_PORT)


if __name__ == "__main__":
    run_server()
