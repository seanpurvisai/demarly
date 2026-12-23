// Synthetic data for the connectors demo. No real people, accounts, companies or addresses.
import type { AgentLink, Approval, Connection, Grant, Tool, Toolkit, ToolRisk } from "./types";

/**
 * What the demo needs. There is no field for an account name, a logo address or a link's MCP address:
 * the provider fills those with blanks, so a demo cannot show whose account is connected.
 */
export interface ConnectorsDemoData {
  connections: Omit<Connection, "account_label" | "logo_url">[];
  toolkits: Pick<Toolkit, "key" | "name" | "description" | "category" | "featured">[];
  /** Keyed by toolkit. */
  tools: Record<string, Tool[]>;
  links: Omit<AgentLink, "mcp_url" | "wake">[];
  grants: Grant[];
  approvals: Approval[];
}

const HOUR = 3_600_000;

const app = (key: string, name: string, description: string, category: string, featured = false) =>
  ({ key, name, description, category, featured });

const toolkits = [
  app("gmail", "Gmail", "Find email threads, draft replies and send messages.", "Email and calendar", true),
  app("googlecalendar", "Google Calendar", "Find free time and schedule events.", "Email and calendar", true),
  app("calendly", "Calendly", "Look up scheduled meetings and invitees.", "Email and calendar"),
  app("slack", "Slack", "Find channel conversations and send updates.", "Communication", true),
  app("zoom", "Zoom", "Find meeting summaries and recordings.", "Communication"),
  app("googlemeet", "Google Meet", "Look up past meetings and their participants.", "Communication"),
  app("notion", "Notion", "Find workspace pages and read project notes.", "Documents and knowledge", true),
  app("googledocs", "Google Docs", "Find documents and read their contents.", "Documents and knowledge"),
  app("googledrive", "Google Drive", "Find files and folders across your Drive.", "Storage", true),
  app("googlesheets", "Google Sheets", "Read spreadsheet ranges and append rows.", "Spreadsheets and data"),
  app("airtable", "Airtable", "Explore bases, tables and their records.", "Spreadsheets and data"),
  app("hubspot", "HubSpot", "Find contacts, companies and sales deals.", "CRM and sales", true),
  app("asana", "Asana", "Track project milestones and assigned tasks.", "Project management"),
  app("linear", "Linear", "Find issues and track project progress.", "Project management", true),
  app("github", "GitHub", "Review repositories, issues and pull requests.", "Developer tools", true),
  app("stripe", "Stripe", "Track customer payments and revenue.", "Finance and payments"),
  app("figma", "Figma", "Inspect design files, components and styles.", "Design"),
  app("linkedin", "LinkedIn", "Share updates on your LinkedIn feed.", "Marketing and social"),
  app("instagram", "Instagram", "Review post performance and audience insights.", "Marketing and social"),
  app("facebook", "Facebook", "Read page posts and audience comments.", "Marketing and social"),
  app("youtube", "YouTube", "Review channel statistics and video details.", "Marketing and social"),
];

const tool = (slug: string, name: string, description: string, risk: ToolRisk, enabled = risk === "read"): Tool =>
  ({ slug, name, description, risk, enabled });

const tools: Record<string, Tool[]> = {
  gmail: [
    tool("GMAIL_FIND", "Find emails", "Search messages and threads.", "read"),
    tool("GMAIL_READ", "Read a thread", "Open one email thread.", "read"),
    tool("GMAIL_DRAFT", "Create a draft", "Write a draft without sending it.", "write", true),
    tool("GMAIL_SEND", "Send an email", "Send a message to its recipients.", "destructive"),
  ],
  googlecalendar: [
    tool("CALENDAR_LIST", "List events", "Read events in a date range.", "read"),
    tool("CALENDAR_FREE", "Find free time", "Look for open slots.", "read"),
    tool("CALENDAR_CREATE", "Create an event", "Add an event to a calendar.", "write"),
    tool("CALENDAR_DELETE", "Delete an event", "Remove an event for everyone.", "destructive"),
  ],
  googledrive: [
    tool("DRIVE_FIND", "Find files", "Search files and folders.", "read"),
    tool("DRIVE_READ", "Read a file", "Read the contents of one file.", "read"),
    tool("DRIVE_DELETE", "Delete a file", "Move a file to the bin.", "destructive"),
  ],
  notion: [
    tool("NOTION_SEARCH", "Search pages", "Find pages by title or content.", "read"),
    tool("NOTION_READ", "Read a page", "Read the blocks on a page.", "read"),
    tool("NOTION_CREATE", "Create a page", "Add a page to a workspace.", "write", true),
  ],
  googledocs: [tool("DOCS_READ", "Read a document", "Open a brief or a draft.", "read")],
  googlesheets: [tool("SHEETS_READ", "Read a range", "Look up lead and audience data.", "read")],
  instagram: [tool("IG_INSIGHTS", "Review insights", "Compare reach and engagement for recent posts.", "read")],
  facebook: [tool("FB_COMMENTS", "Read comments", "Review questions on page posts.", "read")],
  googlemeet: [tool("MEET_LIST", "Find meetings", "Locate discovery calls.", "read")],
  zoom: [tool("ZOOM_SUMMARY", "Read meeting summaries", "Open the notes for a recorded call.", "read")],
  slack: [tool("SLACK_FIND", "Find threads", "Search project discussions.", "read")],
  linkedin: [tool("LINKEDIN_POSTS", "List updates", "Read public updates from the company page.", "read")],
  youtube: [tool("YT_INSIGHTS", "Review analytics", "Compare video performance over time.", "read")],
  hubspot: [
    tool("HUBSPOT_CONTACTS", "Find contacts", "Search contacts and companies.", "read"),
    tool("HUBSPOT_DEALS", "Find deals", "Read deals and their stages.", "read"),
    tool("HUBSPOT_UPDATE", "Update a deal", "Change the stage or details of a deal.", "write", true),
  ],
};

const link = (id: string, kind: AgentLink["kind"], label: string): ConnectorsDemoData["links"][number] => ({
  id, public_id: id, kind, label, status: "active", auth_mode: "oauth", write_policy: "require_approval",
  scopes: ["kb:read", "kb:write", "connectors:read", "connectors:write"],
  agent_count: 1, token_count: 0, last_seen_at: null, created_at: "2026-01-01T09:00:00Z",
});

const grant = (link_id: string, resource_key: string, mode: Grant["mode"]): Grant => ({
  link_id, resource_type: resource_key === "all" ? "knowledge" : "connector", resource_key, mode, tools: null, explicit: true,
});

/** Times are relative to `now`, so "Used 2 hours ago" stays true however old the build is. */
export function sampleConnectorsData(now = Date.now()): ConnectorsDemoData {
  const ago = (hours: number) => new Date(now - hours * HOUR).toISOString();
  const connection = (
    toolkit: string, name: string, tool_mode: Connection["tool_mode"], usedHoursAgo: number | null, picked: string[] | null = null,
  ): ConnectorsDemoData["connections"][number] => ({
    id: `demo-${toolkit}`, toolkit, name, status: "connected", tool_mode, tools: picked,
    connected_at: ago(24 * 14), created_at: ago(24 * 14), last_used_at: usedHoursAgo === null ? null : ago(usedHoursAgo),
  });
  const approval = (id: string, props: Partial<Approval>): Approval => ({
    id, public_id: id, kind: "connector_write", title: "", summary: "", payload: {}, status: "pending", result: null, error: null,
    link_id: null, link_label: null, agent_id: null, handoff_id: null, created_at: ago(1), decided_at: null, ...props,
  });
  return {
    toolkits,
    tools,
    connections: [
      connection("gmail", "Gmail", "custom", 0.5, ["GMAIL_FIND", "GMAIL_READ", "GMAIL_DRAFT"]),
      connection("googlecalendar", "Google Calendar", "read", 3),
      connection("googledrive", "Google Drive", "read", 26),
      connection("notion", "Notion", "read_write", 2),
      connection("hubspot", "HubSpot", "read_write", 5),
      connection("googledocs", "Google Docs", "read", 2),
      connection("googlesheets", "Google Sheets", "read", 6),
      connection("instagram", "Instagram", "read", 1.5),
      connection("facebook", "Facebook", "read", 3),
      connection("googlemeet", "Google Meet", "read", 18),
      connection("zoom", "Zoom", "read", 7),
      connection("slack", "Slack", "read", 0.6),
      connection("linkedin", "LinkedIn", "read", 9),
      connection("youtube", "YouTube", "read", 12),
    ],
    links: [
      { ...link("demo-grok", "grok", "Grok Bot"), agent_count: 5 },
      link("demo-muse", "muse", "Muse"), link("demo-dot", "chatgpt", "Dot"),
      link("demo-claude", "claude", "Claude Duet"), link("demo-hermes", "hermes", "Hermes"),
    ],
    grants: [
      ...["hubspot", "linkedin", "googlesheets", "gmail"].map((key) => grant("demo-grok", key, "read")),
      ...["instagram", "facebook", "youtube", "googlesheets", "notion"].map((key) => grant("demo-muse", key, "read")),
      ...["googledocs", "googledrive", "googlesheets", "notion"].map((key) => grant("demo-dot", key, "read")),
      ...["googlemeet", "zoom", "googledrive", "googlecalendar"].map((key) => grant("demo-hermes", key, "read")),
      ...["slack", "googledrive", "googledocs"].map((key) => grant("demo-claude", key, "read")),
      grant("demo-claude", "gmail", "read_write"),
      grant("demo-claude", "notion", "read_write"),
      grant("demo-muse", "hubspot", "none"),
      grant("demo-hermes", "hubspot", "read_write"),
      grant("demo-hermes", "gmail", "none"),
      grant("demo-hermes", "all", "read"),
    ],
    approvals: [
      approval("APP-12", {
        summary: "Move the Northside renewal deal to Proposal sent", link_id: "demo-hermes", link_label: "Hermes",
        payload: { toolkit: "HubSpot", tool: "HUBSPOT_UPDATE", arguments: { deal: "Northside renewal", stage: "Proposal sent" } },
      }),
      approval("APP-11", {
        kind: "connector_request", title: "Asana", link_id: "demo-claude", link_label: "Claude Duet", created_at: ago(4),
        payload: { toolkit: "asana", toolkit_name: "Asana", reason: "Check the weekly production schedule." },
      }),
      approval("APP-10", {
        summary: "Create a page called Launch checklist", link_id: "demo-claude", link_label: "Claude Duet", status: "executed",
        payload: { toolkit: "Notion", tool: "NOTION_CREATE", arguments: { title: "Launch checklist" } },
        result: { page: "Launch checklist" }, created_at: ago(28), decided_at: ago(27),
      }),
    ],
  };
}
