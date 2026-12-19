"""A terminal client can select a local listener port at authorization time only."""

import pytest

from demarly.mcp.oauth.clients import registered_redirect
from tests.oauth.conftest import query_of


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]", "localhost"])
async def test_new_local_port_is_bound_to_the_code(flow, host):
    f = await flow()
    await f.register(redirect_uris=[f"http://{host}/callback"])
    f.redirect_uri = f"http://{host}:49011/callback"
    await f.authorize()
    await f.approve()
    wrong = await f.exchange(redirect_uri=f"http://{host}:49012/callback")
    assert wrong.json()["error"] == "invalid_grant"
    assert (await f.exchange()).status_code == 200


async def test_confidential_client_still_needs_the_registered_port(flow):
    f = await flow()
    await f.register(token_endpoint_auth_method="client_secret_post")
    response = await f.authorize(redirect_uri="http://127.0.0.1:49123/callback")
    assert query_of(response.headers["location"])["error"] == "invalid_redirect_uri"
    assert not f.request_id


async def test_repeated_resource_is_ambiguous_even_when_identical(flow):
    f = await flow()
    await f.register()
    response = await f.authorize(resource=[f.resource, f.resource])
    assert query_of(response.headers["location"])["error"] == "invalid_target"
    assert not f.request_id


async def test_repeat_login_with_cached_client(flow):
    f = await flow()
    await f.register()
    await f.authorize()
    await f.approve()
    assert (await f.exchange()).status_code == 200
    f.redirect_uri = "http://127.0.0.1:49123/callback"
    await f.authorize()
    decision = await f.decide()
    url = decision.json()["redirect_url"]
    assert url.startswith(f.redirect_uri + "?")
    assert query_of(url)["state"] == f.state


@pytest.mark.parametrize(
    "uri",
    [
        "http://localhost:51832/callback",
        "http://127.0.0.1:51832/callback/",
        "http://127.0.0.1:51832/callback?",
        "http://127.0.0.1:51832/callback?v=1",
        "http://127.0.0.1:51832/%63allback",
        "http://127.0.0.1:51832/callback#extra",
        "http://127.0.0.1:0/callback",
        "http://127.0.0.1:70000/callback",
        "http://127.0.0.1.example:51832/callback",
        "http://127.0.0.1:51832@localhost/callback",
        "https://127.0.0.1:51832/callback",
    ],
)
def test_port_is_the_only_allowed_difference(uri):
    assert not registered_redirect(uri, ["http://127.0.0.1:47011/callback"], public=True)


@pytest.mark.parametrize("origin", ["https://example.test", "https://localhost", "app://localhost"])
def test_other_redirects_still_require_exact_equality(origin):
    original = f"{origin}:4100/callback"
    assert registered_redirect(original, [original], public=True)
    assert not registered_redirect(f"{origin}:4200/callback", [original], public=True)
