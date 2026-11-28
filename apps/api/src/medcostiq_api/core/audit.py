"""Append-only audit trail helper."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import AuditLog, User
from .rate_limiter import client_ip


async def record_audit(
    session: AsyncSession,
    request: Request | None,
    action: str,
    *,
    user: User | None = None,
    actor_email: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    market: str | None = None,
    details: dict[str, Any] | None = None,
    commit: bool = True,
) -> AuditLog:
    row = AuditLog(
        user_id=user.id if user else None,
        actor_email=(user.email if user else actor_email),
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        market=market,
        details=details or {},
        ip=client_ip(request) if request is not None else None,
        request_id=getattr(request.state, "request_id", None) if request is not None else None,
    )
    session.add(row)
    if commit:
        await session.commit()
    return row
