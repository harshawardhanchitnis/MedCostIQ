from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.database import get_db
from ...core.mlbridge import MODE_SPECS
from ...core.money import MARKETS
from ...db.models import ModelVersion

router = APIRouter(prefix="/meta", tags=["meta"])


@router.get("/config")
async def public_config(request: Request) -> dict[str, Any]:
    """Runtime flags for the web app. The demo-account panel (and its password) is served from here, only in
    development/test with demo seeding on, so neither ever ships in the web bundle (APP-16)."""
    from ...seed import DEMO_USERS

    settings = request.app.state.settings
    if not settings.demo_accounts_public:
        return {"demo_accounts_enabled": False, "demo_accounts": [], "demo_password": None}
    return {
        "demo_accounts_enabled": True,
        "demo_accounts": [{"email": email, "name": name, "role": role, "preferred_market": market}
                          for email, name, role, market in DEMO_USERS],
        "demo_password": settings.demo_password.get_secret_value(),
    }


@router.get("/markets")
async def markets() -> list[dict[str, Any]]:
    return [{"market": k, **v} for k, v in MARKETS.items()]


@router.get("/modes")
async def modes(request: Request, market: Literal["US", "IN"] | None = None,
                session: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    rows = (await session.execute(select(ModelVersion).where(ModelVersion.status == "CHAMPION"))).scalars().all()
    champs = {r.mode: r for r in rows}
    svc = request.app.state.model_service
    out = []
    for spec in MODE_SPECS.values():
        if market and spec.market != market:
            continue
        d = spec.to_dict()
        row = champs.get(spec.mode)
        if row is not None:
            d["champion"] = {"id": str(row.id), "registry_key": row.registry_key, "name": row.name,
                             "algorithm": row.algorithm, "version_tag": row.version_tag,
                             "data_provenance": row.data_provenance,
                             "metrics": (row.metrics_json or {}).get("holdout", {})}
        else:
            reg = svc.registry_champion(spec.mode)
            d["champion"] = None if reg is None else {
                "id": None, "registry_key": reg["id"], "name": reg.get("name"), "algorithm": reg.get("algorithm"),
                "version_tag": reg.get("version_tag"), "data_provenance": reg.get("data_provenance"),
                "metrics": (reg.get("metrics") or {}).get("holdout", {}),
            }
        out.append(d)
    return out
