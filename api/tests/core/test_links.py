"""Links and tokens: tenant isolation, hashing, verify, expiry, revoke, scopes."""

from __future__ import annotations

import hashlib
from uuid import uuid4

import pytest

from demarly.core import links
from demarly.errors import ApiError, BadRequest, Forbidden, NotFound


async def test_create_list_get(db, tenant):
    link = await links.create_link(
        tenant, kind="hermes", label="  Hermes on vps-2 ", scopes=["kb:read", "handoffs:work", "kb:read"]
    )
    assert link["public_id"].startswith("lnk_")
    assert link["label"] == "Hermes on vps-2"
    assert link["scopes"] == ["handoffs:work", "kb:read"]
    assert (link["status"], link["auth_mode"], link["last_seen_at"]) == ("pending", "token", None)
    assert link["wake"] == {} and link["config"] == {}

    second = await links.create_link(tenant, kind="claude", label="Claude", scopes=[], auth_mode="oauth")
    assert [row["id"] for row in await links.list_links(tenant)] == [link["id"], second["id"]]
    assert await links.get_link(tenant, link["id"]) == link
    assert await links.get_link_by_public_id(tenant, link["public_id"]) == link
    assert await links.get_link(tenant, uuid4()) is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"kind": "telepathy", "label": "x", "scopes": []},
        {"kind": "custom", "label": "   ", "scopes": []},
        {"kind": "custom", "label": "x", "scopes": ["kb:admin"]},
        {"kind": "custom", "label": "x", "scopes": [], "auth_mode": "password"},
    ],
)
async def test_create_link_validates(db, tenant, kwargs):
    with pytest.raises(BadRequest):
        await links.create_link(tenant, **kwargs)
    assert await links.list_links(tenant) == []


async def test_links_are_isolated_by_tenant(db, tenant, other_tenant, make_link):
    mine = await make_link(label="mine")
    theirs = await make_link(tenant_id=other_tenant, label="theirs")

    assert [row["label"] for row in await links.list_links(tenant)] == ["mine"]
    assert [row["label"] for row in await links.list_links(other_tenant)] == ["theirs"]
    assert await links.get_link(tenant, theirs["id"]) is None
    assert await links.get_link_by_public_id(tenant, theirs["public_id"]) is None

    with pytest.raises(NotFound):
        await links.mint_token(tenant, theirs["id"], name="stolen")
    with pytest.raises(NotFound):
        await links.update_link(tenant, theirs["id"], label="hijacked", scopes=[])
    with pytest.raises(NotFound):
        await links.revoke_link(tenant, theirs["id"])
    assert await links.list_tokens(tenant, theirs["id"]) == []
    assert await db.fetchval("SELECT count(*) FROM link_tokens") == 0
    unchanged = await links.get_link(other_tenant, theirs["id"])
    assert (unchanged["label"], unchanged["status"]) == ("theirs", "pending")
    assert (await links.get_link(tenant, mine["id"]))["label"] == "mine"


async def test_mint_stores_only_a_hash_and_verify_returns_context(db, tenant, make_link):
    link = await make_link(scopes=["kb:read", "connectors:read"], kind="grok")
    token, plaintext = await links.mint_token(tenant, link["id"], name="laptop")

    assert plaintext.startswith("dml_") and len(plaintext) == 47
    assert "token_hash" not in token
    assert token["token_hint"] == plaintext[-4:]
    assert token["scopes"] is None and token["revoked_at"] is None and token["last_used_at"] is None
    stored = await db.fetchrow("SELECT * FROM link_tokens WHERE id = $1", token["id"])
    assert stored["token_hash"] == hashlib.sha256(plaintext.encode()).hexdigest()
    assert plaintext not in str(stored)
    days = await db.fetchval(
        "SELECT extract(epoch FROM expires_at - now()) / 86400 FROM link_tokens WHERE id = $1", token["id"]
    )
    assert 89.9 < float(days) <= 90

    ctx = await links.verify_token(link["public_id"], plaintext)
    assert ctx == links.LinkContext(
        tenant_id=tenant,
        link_id=link["id"],
        public_id=link["public_id"],
        kind="grok",
        scopes=frozenset({"kb:read", "connectors:read"}),
        token_id=token["id"],
    )
    # verify bumps last_used_at / last_seen_at and activates a pending link
    assert await db.fetchval("SELECT last_used_at FROM link_tokens WHERE id = $1", token["id"]) is not None
    seen = await links.get_link(tenant, link["id"])
    assert seen["last_seen_at"] is not None and seen["status"] == "active"
    assert [t["id"] for t in await links.list_tokens(tenant, link["id"])] == [token["id"]]
    assert all("token_hash" not in t for t in await links.list_tokens(tenant, link["id"]))


async def test_verify_rejects_everything_that_does_not_check_out(db, tenant, other_tenant, make_token, make_link):
    _token, plaintext, link = await make_token()
    other_link = await make_link(label="second link")
    _, their_plaintext, their_link = await make_token(await make_link(tenant_id=other_tenant))

    assert await links.verify_token(link["public_id"], plaintext) is not None
    for public_id, presented in [
        (link["public_id"], plaintext[:-1] + ("A" if plaintext[-1] != "A" else "B")),  # one character off
        (link["public_id"], plaintext.removeprefix("dml_")),  # no prefix
        (link["public_id"], ""),
        (link["public_id"], "dml_"),
        (link["public_id"], "dml_" + "x" * 500),
        (link["public_id"], hashlib.sha256(plaintext.encode()).hexdigest()),  # the stored hash is not a credential
        (other_link["public_id"], plaintext),  # right token, wrong link of the same tenant
        (their_link["public_id"], plaintext),  # right token, another tenant's link
        (link["public_id"], their_plaintext),  # another tenant's token on my link
        ("lnk_doesnotexist", plaintext),
        ("", plaintext),
    ]:
        assert await links.verify_token(public_id, presented) is None, (public_id, presented[:12])
    # and the other tenant's token works only on its own link, yielding its own tenant
    ctx = await links.verify_token(their_link["public_id"], their_plaintext)
    assert ctx is not None and ctx.tenant_id == other_tenant


async def test_expired_token_is_refused(db, tenant, make_token):
    token, plaintext, link = await make_token(ttl_days=1)
    assert await links.verify_token(link["public_id"], plaintext) is not None
    await db.execute("UPDATE link_tokens SET expires_at = now() - interval '1 second' WHERE id = $1", token["id"])
    assert await links.verify_token(link["public_id"], plaintext) is None

    forever, forever_plain, _ = await make_token(link, ttl_days=None)
    assert forever["expires_at"] is None
    assert await links.verify_token(link["public_id"], forever_plain) is not None
    with pytest.raises(BadRequest):
        await links.mint_token(tenant, link["id"], name="bad", ttl_days=0)


async def test_revoke_token(db, tenant, other_tenant, make_token):
    token, plaintext, link = await make_token()
    _keep, keep_plain, _ = await make_token(link, name="keep")

    # Another tenant cannot revoke it, and the attempt changes nothing.
    with pytest.raises(NotFound):
        await links.revoke_token(other_tenant, token["id"])
    assert await links.verify_token(link["public_id"], plaintext) is not None

    assert await links.revoke_token(tenant, token["id"]) is None
    assert await links.verify_token(link["public_id"], plaintext) is None
    assert await links.verify_token(link["public_id"], keep_plain) is not None
    first_revoked_at = await db.fetchval("SELECT revoked_at FROM link_tokens WHERE id = $1", token["id"])
    await links.revoke_token(tenant, token["id"])  # idempotent, keeps the original time
    assert await db.fetchval("SELECT revoked_at FROM link_tokens WHERE id = $1", token["id"]) == first_revoked_at
    with pytest.raises(NotFound):
        await links.revoke_token(tenant, uuid4())


async def test_token_scopes_narrow_and_follow_the_link(db, tenant, make_link):
    link = await make_link(scopes=["kb:read", "kb:write", "handoffs:work"])
    _, full = await links.mint_token(tenant, link["id"], name="full")
    narrow_row, narrow = await links.mint_token(tenant, link["id"], name="narrow", scopes=["kb:read"])
    assert narrow_row["scopes"] == ["kb:read"]

    assert (await links.verify_token(link["public_id"], full)).scopes == {"kb:read", "kb:write", "handoffs:work"}
    assert (await links.verify_token(link["public_id"], narrow)).scopes == {"kb:read"}

    with pytest.raises(BadRequest, match="does not hold"):
        await links.mint_token(tenant, link["id"], name="too much", scopes=["connectors:write"])
    with pytest.raises(BadRequest, match="Unknown scope"):
        await links.mint_token(tenant, link["id"], name="typo", scopes=["kb:reed"])

    # Narrowing the link narrows every existing token at once; a token never exceeds its link.
    await links.update_link(tenant, link["id"], scopes=["kb:write", "handoffs:work"])
    assert (await links.verify_token(link["public_id"], full)).scopes == {"kb:write", "handoffs:work"}
    assert (await links.verify_token(link["public_id"], narrow)).scopes == frozenset()

    ctx = await links.verify_token(link["public_id"], full)
    ctx.require_scope("kb:write")
    assert ctx.has_scope("handoffs:work") and not ctx.has_scope("kb:read")
    with pytest.raises(Forbidden) as denied:
        ctx.require_scope("connectors:write")
    assert isinstance(denied.value, ApiError) and denied.value.status_code == 403


async def test_disabled_and_revoked_links_refuse_tokens(db, tenant, make_token):
    _token, plaintext, link = await make_token()
    await links.update_link(tenant, link["id"], status="disabled")
    assert await links.verify_token(link["public_id"], plaintext) is None
    await links.update_link(tenant, link["id"], status="active")
    assert await links.verify_token(link["public_id"], plaintext) is not None

    revoked = await links.revoke_link(tenant, link["id"])
    assert revoked["status"] == "revoked" and revoked["revoked_at"] is not None
    assert await links.verify_token(link["public_id"], plaintext) is None
    assert (
        await db.fetchval("SELECT count(*) FROM link_tokens WHERE link_id = $1 AND revoked_at IS NULL", link["id"]) == 0
    )
    assert await links.list_links(tenant) == []
    assert len(await links.list_links(tenant, include_revoked=True)) == 1
    with pytest.raises(BadRequest):
        await links.mint_token(tenant, link["id"], name="after revoke")
    with pytest.raises(BadRequest):
        await links.update_link(tenant, link["id"], status="zombie")


async def test_touch_link_and_link_context_for_other_credentials(db, tenant, other_tenant, make_link):
    link = await make_link(scopes=["kb:read", "kb:write"], auth_mode="oauth")
    await links.touch_link(other_tenant, link["id"])  # wrong tenant: no effect
    assert (await links.get_link(tenant, link["id"]))["last_seen_at"] is None
    await links.touch_link(tenant, link["id"])
    touched = await links.get_link(tenant, link["id"])
    assert touched["last_seen_at"] is not None and touched["status"] == "active"

    ctx = links.link_context(touched, scopes=["kb:read", "handoffs:delegate"])
    assert ctx.scopes == {"kb:read"} and ctx.token_id is None and ctx.tenant_id == tenant
    assert links.link_context(touched).scopes == {"kb:read", "kb:write"}
