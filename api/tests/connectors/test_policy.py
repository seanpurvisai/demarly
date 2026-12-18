"""The decision table for `decide_tool_access` and the knowledge-mode rules (pure, no database)."""

from __future__ import annotations

import pytest

from demarly.features.connectors import policy
from demarly.features.connectors.provider import fallback_risk, owner_toolkit

R = ["connectors:read"]
RW = ["connectors:read", "connectors:write"]


def decide(
    *,
    scopes=RW,
    status="active",
    tool_mode="read_write",
    tenant_tools=None,
    grant="read",
    grant_tools=None,
    slug="MAIL_X",
    risk="read",
    write_policy="require_approval",
):
    return policy.decide_tool_access(
        scopes=scopes,
        connection_status=status,
        tool_mode=tool_mode,
        tenant_tools=tenant_tools,
        grant_mode=grant,
        grant_tools=grant_tools,
        slug=slug,
        risk=risk,
        write_policy=write_policy,
    )


# (kwargs, expected reason, expected execution)
TABLE = [
    # --- scope ---
    ({"scopes": []}, "missing_scope", None),
    ({"scopes": ["connectors:write"]}, "missing_scope", None),
    ({"scopes": R, "risk": "read"}, "ok", "now"),
    ({"scopes": R, "risk": "write", "grant": "read_write"}, "missing_scope", None),
    (
        {
            "scopes": R,
            "risk": "destructive",
            "grant": "custom",
            "grant_tools": ["MAIL_X"],
            "tool_mode": "custom",
            "tenant_tools": ["MAIL_X"],
        },
        "missing_scope",
        None,
    ),
    # --- connection ---
    ({"status": None}, "not_connected", None),
    ({"status": "pending"}, "connection_inactive", None),
    ({"status": "expired"}, "connection_inactive", None),
    ({"status": "error"}, "connection_inactive", None),
    # --- tenant cap ---
    ({"tool_mode": "read", "risk": "read"}, "ok", "now"),
    ({"tool_mode": "read", "risk": "write", "grant": "read_write"}, "disabled_by_workspace", None),
    ({"tool_mode": "read_write", "risk": "write", "grant": "read_write"}, "ok", "approval"),
    ({"tool_mode": "read_write", "risk": "destructive", "grant": "read_write"}, "disabled_by_workspace", None),
    ({"tool_mode": "custom", "tenant_tools": [], "risk": "read"}, "disabled_by_workspace", None),
    ({"tool_mode": "custom", "tenant_tools": ["MAIL_Y"], "risk": "read"}, "disabled_by_workspace", None),
    ({"tool_mode": "custom", "tenant_tools": ["mail_x"], "risk": "read"}, "ok", "now"),
    ({"tool_mode": "bogus", "risk": "read"}, "disabled_by_workspace", None),
    # --- grant ---
    ({"grant": "none", "risk": "read"}, "not_granted", None),
    ({"grant": "read", "risk": "read"}, "ok", "now"),
    ({"grant": "read", "risk": "write"}, "write_not_granted", None),
    ({"grant": "read_write", "risk": "read"}, "ok", "now"),
    ({"grant": "read_write", "risk": "write"}, "ok", "approval"),
    (
        {"grant": "read_write", "risk": "destructive", "tool_mode": "custom", "tenant_tools": ["MAIL_X"]},
        "write_not_granted",
        None,
    ),
    ({"grant": "custom", "grant_tools": [], "risk": "read"}, "not_granted", None),
    ({"grant": "custom", "grant_tools": ["MAIL_X"], "risk": "read"}, "ok", "now"),
    ({"grant": "custom", "grant_tools": ["MAIL_X"], "risk": "write"}, "ok", "approval"),
    ({"grant": "custom", "grant_tools": ["MAIL_Y"], "risk": "write"}, "write_not_granted", None),
    (
        {
            "grant": "custom",
            "grant_tools": ["MAIL_X"],
            "risk": "destructive",
            "tool_mode": "custom",
            "tenant_tools": ["MAIL_X"],
        },
        "ok",
        "approval",
    ),
    ({"grant": "bogus", "risk": "read"}, "not_granted", None),
    # --- write policy ---
    ({"grant": "read_write", "risk": "write", "write_policy": "allow"}, "ok", "now"),
    ({"grant": "read_write", "risk": "write", "write_policy": "require_approval"}, "ok", "approval"),
    ({"grant": "read_write", "risk": "write", "write_policy": "nonsense"}, "ok", "approval"),
    (
        {
            "grant": "custom",
            "grant_tools": ["MAIL_X"],
            "risk": "destructive",
            "tool_mode": "custom",
            "tenant_tools": ["MAIL_X"],
            "write_policy": "allow",
        },
        "ok",
        "approval",
    ),
    ({"risk": "read", "write_policy": "allow"}, "ok", "now"),
    # --- unknown risk is treated as write ---
    ({"risk": "mystery", "grant": "read"}, "write_not_granted", None),
    ({"risk": "mystery", "grant": "read_write", "write_policy": "allow"}, "ok", "now"),
    ({"risk": "mystery", "tool_mode": "read", "grant": "read_write"}, "disabled_by_workspace", None),
    # --- order: scope before connection before cap before grant ---
    ({"scopes": [], "status": None, "grant": "none"}, "missing_scope", None),
    ({"status": None, "tool_mode": "read", "risk": "write"}, "not_connected", None),
    ({"tool_mode": "read", "grant": "none", "risk": "write"}, "disabled_by_workspace", None),
]


@pytest.mark.parametrize(("kwargs", "reason", "execution"), TABLE)
def test_decision_table(kwargs, reason, execution):
    access = decide(**kwargs)
    assert access.reason == reason
    assert access.allowed is (reason == "ok")
    assert access.execution == execution
    if not access.allowed:
        assert access.message


def test_needs_approval_flag():
    assert decide(grant="read_write", risk="write").needs_approval
    assert not decide(risk="read").needs_approval
    assert not decide(grant="none").needs_approval


@pytest.mark.parametrize(
    ("scopes", "grant", "expected"),
    [
        ([], None, "none"),
        (["kb:read"], None, "read"),
        (["kb:read", "kb:write"], None, "propose"),
        (["kb:write"], None, "propose"),
        (["kb:read"], "propose", "read"),  # a grant never exceeds the scopes
        (["kb:read", "kb:write"], "read", "read"),
        (["kb:read", "kb:write"], "none", "none"),
        ([], "read", "none"),
        (["kb:read"], "bogus", "read"),
    ],
)
def test_knowledge_modes(scopes, grant, expected):
    assert policy.effective_knowledge_mode(scopes, grant) == expected


def test_owner_toolkit_prefers_the_longest_known_prefix():
    known = {"reddit", "reddit_ads", "zoho", "zoho_invoice", "mail"}
    assert owner_toolkit("REDDIT_ADS_CREATE_POST", known) == "reddit_ads"
    assert owner_toolkit("REDDIT_CREATE_POST", known) == "reddit"
    assert owner_toolkit("zoho_invoice_list", known) == "zoho_invoice"
    assert owner_toolkit("SLACK_SEND", known) is None
    assert owner_toolkit("MAILCHIMP_LIST", known) is None  # "mail" does not own MAILCHIMP_*


def test_fallback_risk_is_conservative():
    assert fallback_risk("FOO_GET_THING") == "write"  # unknown means write, even with a read-ish name
    assert fallback_risk("FOO_DELETE_THING") == "destructive"
    assert fallback_risk("FOO_TRASH_MESSAGE") == "destructive"
