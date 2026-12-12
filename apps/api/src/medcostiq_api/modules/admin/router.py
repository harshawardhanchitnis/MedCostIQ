from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.audit import record_audit
from ...core.database import LIKE_ESCAPE, contains_pattern, get_db
from ...core.exceptions import AppError, not_found
from ...core.security import require_admin
from ...db.models import AuditLog, User
from ..auth.service import revoke_user_sessions

router = APIRouter(prefix="/admin", tags=["admin"])


class RoleUpdate(BaseModel):
    role: Literal["MEMBER", "ACTUARY", "ADMIN"]


class StatusUpdate(BaseModel):
    is_active: bool


def user_to_dict(u: User) -> dict[str, Any]:
    return {"id": str(u.id), "email": u.email, "full_name": u.full_name, "role": u.role,
            "preferred_market": u.preferred_market, "is_active": u.is_active, "created_at": u.created_at.isoformat(),
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None}


@router.get("/users")
async def users(q: str | None = Query(default=None, max_length=200), role: str | None = None,
                limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
                session: AsyncSession = Depends(get_db), _: User = Depends(require_admin)) -> dict[str, Any]:
    stmt = select(User)
    if q:
        like = contains_pattern(q)
        stmt = stmt.where(or_(func.lower(User.email).like(like, escape=LIKE_ESCAPE),
                              func.lower(User.full_name).like(like, escape=LIKE_ESCAPE)))
    if role:
        stmt = stmt.where(User.role == role.upper())
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await session.execute(stmt.order_by(User.created_at).limit(limit).offset(offset))).scalars().all()
    return {"total": int(total), "items": [user_to_dict(u) for u in rows]}


@router.patch("/users/{user_id}/role")
async def set_role(user_id: uuid.UUID, body: RoleUpdate, request: Request, session: AsyncSession = Depends(get_db),
                   admin: User = Depends(require_admin)) -> dict[str, Any]:
    target = await session.get(User, user_id)
    if target is None:
        raise not_found("User")
    if target.id == admin.id and body.role != "ADMIN":
        raise AppError(409, "Admins cannot demote themselves", code="self-demotion")
    old = target.role
    target.role = body.role
    await record_audit(session, request, "admin.role_change", user=admin, resource_type="user",
                       resource_id=str(target.id), details={"from": old, "to": body.role, "email": target.email},
                       commit=False)
    await session.commit()
    return user_to_dict(target)


@router.patch("/users/{user_id}/status")
async def set_status(user_id: uuid.UUID, body: StatusUpdate, request: Request, session: AsyncSession = Depends(get_db),
                     admin: User = Depends(require_admin)) -> dict[str, Any]:
    """Deactivate (or reactivate) an account. Deactivation takes effect at once: access tokens of an inactive user are
    rejected and every refresh-token family is revoked."""
    target = await session.get(User, user_id)
    if target is None:
        raise not_found("User")
    if target.id == admin.id and not body.is_active:
        raise AppError(409, "Admins cannot deactivate themselves", code="self-deactivation")
    if target.is_active != body.is_active:
        target.is_active = body.is_active
        if not body.is_active:
            await revoke_user_sessions(session, target.id)
        await record_audit(session, request, "admin.user_reactivated" if body.is_active else "admin.user_deactivated",
                           user=admin, resource_type="user", resource_id=str(target.id),
                           details={"email": target.email}, commit=False)
        await session.commit()
    return user_to_dict(target)


@router.get("/audit-logs")
async def audit_logs(q: str | None = Query(default=None, max_length=200), action: str | None = None,
                     market: Literal["US", "IN"] | None = None, limit: int = Query(default=100, ge=1, le=500),
                     offset: int = Query(default=0, ge=0), session: AsyncSession = Depends(get_db),
                     _: User = Depends(require_admin)) -> dict[str, Any]:
    stmt = select(AuditLog)
    if q:
        like = contains_pattern(q)
        stmt = stmt.where(or_(func.lower(AuditLog.actor_email).like(like, escape=LIKE_ESCAPE),
                              func.lower(AuditLog.action).like(like, escape=LIKE_ESCAPE),
                              func.lower(AuditLog.resource_id).like(like, escape=LIKE_ESCAPE)))
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if market:
        stmt = stmt.where(AuditLog.market == market)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await session.execute(stmt.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset))).scalars().all()
    return {"total": int(total), "items": [{
        "id": str(r.id), "created_at": r.created_at.isoformat(), "actor_email": r.actor_email, "action": r.action,
        "resource_type": r.resource_type, "resource_id": r.resource_id, "market": r.market, "details": r.details,
        "ip": r.ip, "request_id": r.request_id} for r in rows]}
