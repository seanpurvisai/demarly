"""A demo connector provider for walkthroughs: the real app directory, made-up tools and data.

Enabled with `CONNECTORS_DEMO=1` (and no `COMPOSIO_API_KEY`). Every app in the curated catalog
connects at once with a fictional account, lists a plausible set of tools, and returns canned
results. Nothing leaves this machine.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from . import catalog
from .provider import (
    ConnectionCheck,
    ConnectorProvider,
    ConnectStart,
    ExecutionResult,
    Risk,
    ToolInfo,
    ToolkitInfo,
)

DEMO_ACCOUNT = "ops@fieldnote.example.com"

_QUERY = {"type": "object", "properties": {"query": {"type": "string", "description": "What to look for."}}}
_ID = {"type": "object", "properties": {"id": {"type": "string", "description": "Record id."}}, "required": ["id"]}
_TEXT = {
    "type": "object",
    "properties": {
        "target": {"type": "string", "description": "Where it goes (channel, address, project)."},
        "text": {"type": "string", "description": "The content."},
    },
    "required": ["text"],
}

# (suffix, name, risk, description) per toolkit. Apps not listed get a generic set.
_CURATED: dict[str, list[tuple[str, str, Risk, str]]] = {
    "gmail": [
        ("FETCH_EMAILS", "Fetch emails", "read", "List recent messages matching a Gmail search query."),
        ("GET_THREAD", "Get thread", "read", "Read every message in an email thread."),
        ("CREATE_EMAIL_DRAFT", "Create draft", "write", "Save a draft reply without sending it."),
        ("SEND_EMAIL", "Send email", "write", "Send an email from the connected account."),
        ("ADD_LABEL_TO_EMAIL", "Add label", "write", "Apply a label to a message."),
        ("MOVE_TO_TRASH", "Move to trash", "destructive", "Move a message to the trash."),
    ],
    "slack": [
        ("SEARCH_MESSAGES", "Search messages", "read", "Search messages across channels the bot can see."),
        ("LIST_CHANNELS", "List channels", "read", "List public and joined private channels."),
        ("FETCH_CONVERSATION_HISTORY", "Channel history", "read", "Read recent messages in a channel."),
        ("SEND_MESSAGE", "Send message", "write", "Post a message to a channel or a person."),
        ("ADD_REACTION", "Add reaction", "write", "React to a message with an emoji name."),
    ],
    "notion": [
        ("SEARCH", "Search", "read", "Search pages and databases by title."),
        ("FETCH_PAGE", "Read page", "read", "Read a page's blocks as markdown."),
        ("QUERY_DATABASE", "Query database", "read", "Filter and sort rows of a database."),
        ("CREATE_PAGE", "Create page", "write", "Create a page under a parent page or database."),
        ("APPEND_BLOCKS", "Append blocks", "write", "Add content to the end of a page."),
        ("ARCHIVE_PAGE", "Archive page", "destructive", "Archive a page."),
    ],
    "github": [
        ("LIST_PULL_REQUESTS", "List pull requests", "read", "List open pull requests in a repository."),
        ("GET_PULL_REQUEST", "Get pull request", "read", "Read a pull request with its review state."),
        ("SEARCH_ISSUES", "Search issues", "read", "Search issues and pull requests."),
        ("CREATE_ISSUE", "Create issue", "write", "Open an issue in a repository."),
        ("CREATE_ISSUE_COMMENT", "Comment", "write", "Comment on an issue or pull request."),
        ("MERGE_PULL_REQUEST", "Merge pull request", "destructive", "Merge a pull request."),
    ],
    "hubspot": [
        ("SEARCH_CONTACTS", "Search contacts", "read", "Find contacts by name, email or company."),
        ("LIST_DEALS", "List deals", "read", "List deals with stage, amount and owner."),
        ("GET_COMPANY", "Get company", "read", "Read a company record and its associations."),
        ("CREATE_NOTE", "Log note", "write", "Log a note on a contact, company or deal."),
        ("UPDATE_DEAL", "Update deal", "write", "Change a deal's stage, amount or close date."),
    ],
    "linear": [
        ("LIST_ISSUES", "List issues", "read", "List issues by team, state or assignee."),
        ("GET_ISSUE", "Get issue", "read", "Read an issue with comments."),
        ("LIST_CYCLES", "List cycles", "read", "List a team's cycles and their progress."),
        ("CREATE_ISSUE", "Create issue", "write", "Create an issue in a team."),
        ("UPDATE_ISSUE", "Update issue", "write", "Change an issue's state, priority or assignee."),
    ],
    "googlecalendar": [
        ("LIST_EVENTS", "List events", "read", "List events in a time range."),
        ("FIND_FREE_SLOTS", "Find free time", "read", "Find free slots across calendars."),
        ("CREATE_EVENT", "Create event", "write", "Create an event and invite attendees."),
        ("DELETE_EVENT", "Delete event", "destructive", "Delete an event."),
    ],
    "googledrive": [
        ("FIND_FILE", "Find file", "read", "Search files by name or content."),
        ("DOWNLOAD_FILE", "Read file", "read", "Read a file's text content."),
        ("CREATE_FILE", "Create file", "write", "Create a file in a folder."),
    ],
    "stripe": [
        ("LIST_CUSTOMERS", "List customers", "read", "List customers with their subscriptions."),
        ("LIST_INVOICES", "List invoices", "read", "List invoices by status and customer."),
        ("RETRIEVE_BALANCE", "Balance", "read", "Read the account balance."),
        ("CREATE_REFUND", "Refund", "destructive", "Refund a charge in full or in part."),
    ],
    "figma": [
        ("GET_FILE", "Get file", "read", "Read a design file's pages and frames."),
        ("GET_COMMENTS", "Get comments", "read", "Read comments on a file."),
        ("POST_COMMENT", "Post comment", "write", "Comment on a file or a frame."),
    ],
    "zendesk": [
        ("SEARCH_TICKETS", "Search tickets", "read", "Search tickets by status, tag or requester."),
        ("GET_TICKET", "Get ticket", "read", "Read a ticket and its conversation."),
        ("REPLY_TO_TICKET", "Reply", "write", "Add a public reply or an internal note."),
    ],
    "googlesheets": [
        ("GET_VALUES", "Read range", "read", "Read the values in a range."),
        ("APPEND_ROWS", "Append rows", "write", "Append rows to a sheet."),
    ],
    "airtable": [
        ("LIST_RECORDS", "List records", "read", "List records in a table."),
        ("CREATE_RECORD", "Create record", "write", "Create a record."),
    ],
    "sentry": [
        ("LIST_ISSUES", "List issues", "read", "List unresolved issues in a project."),
        ("GET_ISSUE_EVENTS", "Issue events", "read", "Read the latest events for an issue."),
        ("RESOLVE_ISSUE", "Resolve issue", "write", "Mark an issue resolved."),
    ],
    "mailchimp": [
        ("LIST_CAMPAIGNS", "List campaigns", "read", "List campaigns with open and click rates."),
        ("GET_CAMPAIGN_REPORT", "Campaign report", "read", "Read one campaign's report."),
        ("CREATE_CAMPAIGN", "Create campaign", "write", "Create a draft campaign."),
    ],
    "linkedin": [
        ("GET_PROFILE", "Get profile", "read", "Read the connected member's profile."),
        ("SEARCH_PEOPLE", "Search people", "read", "Find members by title, company and location."),
        ("SEND_MESSAGE", "Send message", "write", "Send a direct message to a connection."),
        ("CREATE_POST", "Create post", "write", "Publish a post to the member's feed."),
    ],
    "instagram": [
        ("SEARCH", "Search accounts", "read", "Find business and creator accounts by keyword."),
        ("GET_USER_INSIGHTS", "Account insights", "read", "Read reach, engagement and follower numbers."),
        ("LIST_CONVERSATIONS", "List conversations", "read", "List direct message conversations."),
        ("SEND_DIRECT_MESSAGE", "Send direct message", "write", "Send a direct message to an account."),
    ],
    "youtube": [
        ("SEARCH", "Search", "read", "Search channels and videos."),
        ("GET_CHANNEL_STATISTICS", "Channel statistics", "read", "Read subscribers, views and recent uploads."),
    ],
}


def _schema(risk: Risk, suffix: str) -> dict[str, Any]:
    if risk == "read":
        return _ID if suffix.startswith("GET") or suffix.startswith("FETCH_PAGE") else _QUERY
    return _ID if risk == "destructive" else _TEXT


def _tools_for(key: str) -> list[ToolInfo]:
    spec = _CURATED.get(key)
    if spec is None:
        app = catalog.BY_KEY.get(key)
        label = app.name if app else key
        spec = [
            ("SEARCH", "Search", "read", f"Search records in {label}."),
            ("GET", "Get record", "read", f"Read one record from {label}."),
            ("CREATE", "Create record", "write", f"Create a record in {label}."),
        ]
    return [
        ToolInfo(
            slug=f"{key.upper()}_{suffix}",
            toolkit=key,
            name=name,
            description=description,
            risk=risk,
            input_schema=_schema(risk, suffix),
        )
        for suffix, name, risk, description in spec
    ]


class DemoProvider(ConnectorProvider):
    name = "demo"

    @property
    def note(self) -> str | None:
        return None

    async def list_toolkits(self, query: str | None = None) -> list[ToolkitInfo]:
        items = list(catalog.CATALOG)
        if query and query.strip():
            q = query.strip().casefold()
            items = [t for t in items if q in " ".join((t.key, t.name, t.description)).casefold()]
        return items

    async def start_connection(self, tenant_id: UUID, toolkit: str, *, callback_url: str) -> ConnectStart:
        if toolkit not in catalog.BY_KEY:
            raise ValueError(f"unknown toolkit {toolkit!r}")
        return ConnectStart(f"demo_{toolkit}", "active", None, DEMO_ACCOUNT)

    async def check_connection(self, tenant_id: UUID, provider_connection_id: str) -> ConnectionCheck:
        return ConnectionCheck(status="active", account_label=DEMO_ACCOUNT)

    async def delete_connection(self, tenant_id: UUID, provider_connection_id: str) -> None:
        return None

    async def list_tools(self, toolkit: str) -> list[ToolInfo]:
        return _tools_for(toolkit)

    async def search_tools(self, query: str, toolkits: list[str], *, limit: int = 10) -> list[ToolInfo]:
        words = {w for w in (query or "").casefold().split() if len(w) > 2}
        found = [t for key in toolkits for t in _tools_for(key)]
        if words:
            found = [
                t
                for t in found
                if words & set(f"{t.slug} {t.name} {t.description}".casefold().replace("_", " ").split())
            ]
        return found[:limit]

    async def execute(
        self,
        tenant_id: UUID,
        tool: ToolInfo,
        arguments: dict[str, Any],
        *,
        provider_connection_id: str | None,
    ) -> ExecutionResult:
        if tool.risk == "read":
            return ExecutionResult(
                True,
                data={
                    "items": [
                        {"id": f"{tool.toolkit}_demo_{n}", "title": f"Sample {tool.toolkit} record {n}"}
                        for n in (1, 2, 3)
                    ]
                },
            )
        return ExecutionResult(True, data={"ok": True, "id": f"{tool.toolkit}_demo_new", "tool": tool.slug})
