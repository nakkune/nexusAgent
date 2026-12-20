from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_agent.api.deps import get_db_session, require_auth
from nexus_agent.db.models import AgentPresetORM
from nexus_agent.domain.schemas import PresetCreateRequest

router = APIRouter(prefix="/presets", tags=["presets"], dependencies=[Depends(require_auth)])


def _serialize_preset(p: AgentPresetORM) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "system_prompt": p.system_prompt,
        "default_provider_id": p.default_provider_id,
        "default_model": p.default_model,
        "model_params": p.model_params or {},
        "allowed_mcp_servers": p.allowed_mcp_servers,
    }


@router.get("")
async def list_presets(session: AsyncSession = Depends(get_db_session)) -> list[dict[str, Any]]:
    rows = (await session.execute(select(AgentPresetORM))).scalars().all()
    return [_serialize_preset(r) for r in rows]


@router.post("", status_code=201)
async def create_preset(
    body: PresetCreateRequest,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    if await session.get(AgentPresetORM, body.id):
        raise HTTPException(status_code=409, detail="Preset ID already exists")
    row = AgentPresetORM(
        id=body.id,
        name=body.name,
        description=body.description,
        system_prompt=body.system_prompt,
        default_provider_id=body.default_provider_id,
        default_model=body.default_model,
        model_params=body.model_params.model_dump(),
        allowed_mcp_servers=body.allowed_mcp_servers,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _serialize_preset(row)


@router.delete("/{preset_id}")
async def delete_preset(
    preset_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    row = await session.get(AgentPresetORM, preset_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Preset not found")
    await session.delete(row)
    await session.commit()
    return {"deleted": preset_id}
