import asyncio
import json
import re
from dataclasses import replace
from pathlib import Path
from typing import get_args
from uuid import UUID

import pytest

from demarly.auth import current_principal
from demarly.features.managed_agents.schemas import Color

BASE = "/api/managed-agents"
WEB_MODEL = Path(__file__).resolve().parents[3] / "web/src/features/agents/managed-model.ts"
COLORS = get_args(Color.__value__)
BODY = {"name": "Research", "model_id": "demo-grok", "color": "lime"}


async def test_emblem_options_match_web_palette(client):
    web_model = await asyncio.to_thread(WEB_MODEL.read_text, encoding="utf-8")
    ids = re.search(r"export const MANAGED_COLOR_IDS = (\[[^\]]*\]) as const;", web_model)
    assert ids is not None
    web_ids = json.loads(ids[1])
    assert len(set(web_ids)) == len(web_ids) == 32

    response = await client.get(f"{BASE}/options")
    assert response.status_code == 200
    assert response.json()["colors"] == [{"id": color, "label": color.capitalize()} for color in web_ids]


@pytest.mark.parametrize(("initial", "updated"), tuple(zip(COLORS, COLORS[1:] + COLORS[:1], strict=True)))
async def test_emblem_colors_create_and_update(client, db, tenant, monkeypatch, initial, updated):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    created = await client.post(BASE, headers={"Idempotency-Key": "create"}, json={**BODY, "color": initial})
    assert created.status_code == 202, created.text
    agent = UUID(created.json()["agent_id"])
    detail = await client.get(f"/api/agents/{agent}")
    assert detail.json()["managed"]["color"] == initial

    result = await client.patch(f"{BASE}/{agent}", json={"color": updated})
    assert result.status_code == 200, result.text
    assert result.json()["managed"]["color"] == updated
    assert await db.fetchval(
        "SELECT color FROM managed_agents WHERE tenant_id=$1 AND agent_id=$2", tenant, agent
    ) == updated


async def test_unknown_colour_is_rejected_and_foreign_tenant_cannot_update_colour(
    app, client, db, tenant, other_tenant, principal, monkeypatch
):
    monkeypatch.setenv("DEMARLY_MANAGED_AGENTS_PROVIDER", "fake")
    headers = {"Idempotency-Key": "create"}
    rejected = await client.post(BASE, headers=headers, json={**BODY, "color": "ultraviolet"})
    assert rejected.status_code == 422

    created = await client.post(BASE, headers=headers, json=BODY)
    assert created.status_code == 202
    agent = UUID(created.json()["agent_id"])
    path = f"{BASE}/{agent}"
    rejected = await client.patch(path, json={"color": "ultraviolet"})
    assert rejected.status_code == 422

    app.dependency_overrides[current_principal] = lambda: replace(principal, tenant_id=other_tenant)
    foreign = await client.patch(path, json={"color": "lagoon"})
    assert foreign.status_code == 404
    assert await db.fetchval(
        "SELECT color FROM managed_agents WHERE tenant_id=$1 AND agent_id=$2", tenant, agent
    ) == "lime"
