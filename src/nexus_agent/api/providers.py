from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from nexus_agent.api.deps import AppContainer, get_container, get_db_session, require_auth
from nexus_agent.core.security import SecretVault
from nexus_agent.db.models import LLMProviderORM
from nexus_agent.domain.enums import ProviderType
from nexus_agent.domain.schemas import ProviderCreateRequest, ProviderUpdateRequest
from nexus_agent.llm.local_utils import discover_local_runtimes
from nexus_agent.llm.ollama_provider import OllamaProvider

router = APIRouter(prefix="/providers", tags=["providers"], dependencies=[Depends(require_auth)])


def _serialize_provider(p: LLMProviderORM, vault: SecretVault) -> dict[str, Any]:
    raw_key = vault.decrypt(p.encrypted_api_key)
    return {
        "id": p.id,
        "name": p.name,
        "provider_type": p.provider_type,
        "base_url": p.base_url,
        "masked_api_key": SecretVault.mask(raw_key),
        "has_api_key": bool(raw_key),
        "available_models": p.available_models or [],
        "model_capabilities": p.model_capabilities or {},
        "extra_params": p.extra_params or {},
        "is_local": p.is_local,
        "timeout_seconds": p.timeout_seconds,
        "is_default": p.is_default,
        "is_enabled": p.is_enabled,
    }


@router.get("")
async def list_providers(
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> list[dict[str, Any]]:
    rows = (await session.execute(select(LLMProviderORM).order_by(LLMProviderORM.is_default.desc()))).scalars().all()
    return [_serialize_provider(r, container.vault) for r in rows]


@router.get("/local/discover")
async def discover_local_providers(container: AppContainer = Depends(get_container)) -> dict[str, Any]:
    s = container.settings
    custom_urls = [s.ollama_base_url, s.lmstudio_base_url, s.vllm_base_url, s.llamacpp_base_url]
    found = await discover_local_runtimes(custom_urls=custom_urls)
    return {"discovered": found}


@router.post("", status_code=201)
async def create_provider(
    body: ProviderCreateRequest,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    pid = body.id or f"prov_{uuid.uuid4().hex[:8]}"
    if await session.get(LLMProviderORM, pid):
        raise HTTPException(status_code=409, detail="Provider ID already exists")

    row = LLMProviderORM(
        id=pid,
        name=body.name,
        provider_type=body.provider_type.value,
        base_url=body.base_url,
        encrypted_api_key=container.vault.encrypt(body.api_key),
        available_models=body.available_models,
        extra_params=body.extra_params,
        is_local=body.is_local or body.provider_type == ProviderType.OLLAMA,
        timeout_seconds=body.timeout_seconds,
        is_default=body.is_default,
        is_enabled=body.is_enabled,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _serialize_provider(row, container.vault)


@router.patch("/{provider_id}")
async def update_provider(
    provider_id: str,
    body: ProviderUpdateRequest,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    row = await session.get(LLMProviderORM, provider_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Provider not found")

    if body.name is not None:
        row.name = body.name
    if body.base_url is not None:
        row.base_url = body.base_url
    if body.api_key is not None:
        row.encrypted_api_key = container.vault.encrypt(body.api_key)
    if body.is_local is not None:
        row.is_local = body.is_local
    if body.timeout_seconds is not None:
        row.timeout_seconds = body.timeout_seconds
    if body.extra_params is not None:
        row.extra_params = body.extra_params
    if body.available_models is not None:
        row.available_models = body.available_models
    if body.is_default is not None:
        row.is_default = body.is_default
    if body.is_enabled is not None:
        row.is_enabled = body.is_enabled

    await session.commit()
    await session.refresh(row)
    return _serialize_provider(row, container.vault)


@router.delete("/{provider_id}")
async def delete_provider(
    provider_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, str]:
    row = await session.get(LLMProviderORM, provider_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    await session.delete(row)
    await session.commit()
    return {"deleted": provider_id}


@router.post("/{provider_id}/test")
async def test_provider_connection(
    provider_id: str,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    row = await session.get(LLMProviderORM, provider_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    adapter = container.llm_registry.build_from_orm(row)
    ok = await adapter.health_check()
    models: list[str] = []
    if ok:
        try:
            models = await adapter.list_models()
            if models:
                row.available_models = models
                await session.commit()
        except Exception:
            models = row.available_models or []
    return {"provider_id": provider_id, "ok": ok, "models": models}


@router.get("/{provider_id}/runtime-status")
async def get_local_runtime_status(
    provider_id: str,
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    row = await session.get(LLMProviderORM, provider_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    adapter = container.llm_registry.build_from_orm(row)
    if not isinstance(adapter, OllamaProvider):
        return {"provider_id": provider_id, "runtime": row.provider_type, "models_loaded": []}
    try:
        status = await adapter.get_runtime_status()
        return {"provider_id": provider_id, "runtime": "ollama", **status}
    except Exception as exc:
        return {"provider_id": provider_id, "runtime": "ollama", "error": str(exc)}


@router.post("/{provider_id}/models/pull")
async def pull_ollama_model(
    provider_id: str,
    body: dict[str, str],
    container: AppContainer = Depends(get_container),
    session: AsyncSession = Depends(get_db_session),
):
    row = await session.get(LLMProviderORM, provider_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    adapter = container.llm_registry.build_from_orm(row)
    if not isinstance(adapter, OllamaProvider):
        raise HTTPException(status_code=400, detail="Model pull is only supported for Ollama providers.")
    model_name = body.get("model", "").strip()
    if not model_name:
        raise HTTPException(status_code=400, detail="Field 'model' is required.")

    async def _stream():
        async for prog in adapter.pull_model(model_name):
            yield {"event": "progress", "data": json.dumps(prog, ensure_ascii=False)}
        yield {"event": "done", "data": json.dumps({"model": model_name})}

    return EventSourceResponse(_stream())
