import pytest


@pytest.fixture
def create_agent(client):
    async def create(name, capabilities, *, ready=True, title="Specialist"):
        response = await client.post("/api/links", json={"kind": "custom", "label": name})
        assert response.status_code == 201, response.text
        link = response.json()
        response = await client.patch(f"/api/links/{link['id']}", json={"status": "active"})
        assert response.status_code == 200, response.text
        response = await client.post(
            "/api/agents",
            json={
                "name": name,
                "title": title,
                "capabilities": capabilities,
                "adapter_type": "mailbox",
                "link_id": link["id"],
            },
        )
        assert response.status_code == 201, response.text
        agent = response.json()
        if ready:
            assert (await client.post(f"/api/agents/{agent['id']}/pause")).status_code == 200
            response = await client.post(f"/api/agents/{agent['id']}/resume")
            assert response.status_code == 200, response.text
            agent = response.json()
            assert agent["status"] == "ready"
        return agent

    return create
