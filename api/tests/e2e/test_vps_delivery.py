import asyncio
import json
import re
from uuid import uuid4

import pytest
from websockets.asyncio.client import connect

from demarly.features.vps_connector.schemas import SCHEMA
from tests.agents.test_connect import BASE, create, mint, tool


@pytest.mark.parametrize(
    ("product", "harness", "valid_result"),
    [("hermes", "hermes", True), ("hermes", "hermes", False), ("openclaw", "mailbox", True)],
)
async def test_vps_shared_attempt_proves_driver_turn_or_mailbox_nudge(live_api, product, harness, valid_result):
    attempt = await create(live_api, product)
    path = f"{BASE}/{attempt['id']}"
    code = re.search(r"dvp_[A-Za-z0-9_-]+", attempt["setup_message"])[0]
    assert code in (await live_api.get(path)).json()["setup_message"]
    assert attempt["pairing_expires_at"] and f"--harness {harness}" in attempt["setup_message"]
    manual = await mint(live_api, attempt)
    assert (await tool(live_api, attempt, manual, "demarly_register"))["error"]
    assert (await live_api.get(path)).json()["agent_id"] is None
    wrong = "mailbox" if harness == "hermes" else "hermes"
    assert (await live_api.post("/api/vps/redeem", json={"code": code, "harness": wrong})).status_code == 401
    payload = {"code": code, "harness": harness}
    pairing = await live_api.post("/api/vps/redeem", json=payload)
    assert pairing.status_code == 200, pairing.text
    assert (await live_api.post("/api/vps/redeem", json=payload)).status_code == 401
    authorized = (await live_api.get(path)).json()
    assert authorized["phase"] == "authorized" and code not in authorized["setup_message"]
    credentials = pairing.json()
    token = credentials["mcp_token"]
    agent = await tool(live_api, attempt, token, "demarly_register")
    assert agent["product"] == product
    assert await tool(live_api, attempt, token, "demarly_register") == agent
    testing = (await live_api.get(path)).json()
    assert testing["phase"] == "testing_wake"
    check_id = testing["delivery_check_id"]

    url = str(live_api.base_url).replace("http://", "ws://").rstrip("/") + credentials["websocket_path"]
    options = {
        "subprotocols": [SCHEMA],
        "additional_headers": {"Authorization": f"Bearer {credentials['socket_token']}"},
        "proxy": None,
    }
    hello = {"type": "hello", "schema": SCHEMA, "instance_id": str(uuid4())}
    async with connect(url, **options) as socket:
        await socket.send(json.dumps({**hello, "check_only": True}))
        assert json.loads(await socket.recv())["type"] == "welcome"
    assert (await live_api.get(path)).json()["phase"] == "testing_wake"
    async with connect(url, **options) as socket:
        await socket.send(json.dumps(hello))
        assert json.loads(await socket.recv())["agent_id"] == agent["agent_public_id"]
        async with asyncio.timeout(15):
            while (message := json.loads(await socket.recv()))["type"] != ("job" if harness == "hermes" else "nudge"):
                pass
        assert (await live_api.get(path)).json()["phase"] == "testing_wake"
        if harness == "hermes":
            assert check_id in message["job"]["input"]
            frame = {"schema": SCHEMA, "type": "event", "run_id": message["run_id"]}
            await socket.send(
                json.dumps(
                    {
                        **frame,
                        "seq": 1,
                        "event": "run.started",
                        "data": {"remote_id": "driver-test"},
                    }
                )
            )
            assert json.loads(await socket.recv())["seq"] == 1
            assert (await live_api.get(path)).json()["phase"] == "testing_wake"
            await socket.send(
                json.dumps(
                    {
                        **frame,
                        "seq": 2,
                        "event": "run.completed",
                        "data": {"output": check_id if valid_result else "Unrelated output", "settled": True},
                    }
                )
            )
            assert json.loads(await socket.recv())["seq"] == 2
        else:
            await socket.send(
                json.dumps(
                    {
                        "schema": SCHEMA,
                        "type": "nudge_ack",
                        "handoff_id": message["handoff_id"],
                        "revision": message["revision"],
                    }
                )
            )
            assert (await live_api.get(path)).json()["phase"] == "testing_wake"
            handoff = message["wake"]["handoff"]
            await tool(live_api, attempt, token, "handoff_accept", id=handoff)
            await tool(live_api, attempt, token, "handoff_finish", id=handoff, result={"summary": check_id})
        async with asyncio.timeout(10):
            while (status := (await live_api.get(path)).json())["phase"] == "testing_wake":
                await asyncio.sleep(0.05)
        if valid_result:
            assert status["phase"] == "connected" and status["delivery_mode"] == "wakes_on_handoff"
        else:
            assert status["phase"] == "failed" and status["delivery_mode"] == "unverified"
            assert status["error_code"] == "delivery_test_failed"
