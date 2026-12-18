"""Directory of the original Demarly apps, independent of credentials and tenant data."""

from .provider import ToolkitInfo

# The original product used four display-side aliases. Tools and stored connections
# use the actual Composio toolkit slug so grants and tool ownership agree.
ALIASES = {
    "google_drive": "googledrive",
    "google_sheets": "googlesheets",
    "google_calendar": "googlecalendar",
    "teams": "microsoft_teams",
}

FEATURED = (
    "gmail", "slack", "notion", "github", "hubspot", "stripe", "googlecalendar", "linear",
    "googledrive", "microsoft_teams", "figma", "asana", "salesforce", "outlook", "googlesheets",
    "zoom", "dropbox", "jira", "airtable", "zendesk",
)

_DIRECTORY = {
    "Communication": (
        ("slack", "Slack", "Find channel conversations and send updates."),
        ("discord", "Discord", "Look up servers, channels and members."),
        ("teams", "Microsoft Teams", "Catch up on team chats and channels."),
        ("whatsapp", "WhatsApp", "Look up business profiles and message templates."),
        ("dialpad", "Dialpad", "Find teammates, rooms and company channels."),
        ("zoom", "Zoom", "Find meeting summaries and recordings."),
        ("googlemeet", "Google Meet", "Look up past meetings and their participants."),
        ("webex", "Webex", "Find team spaces and read messages."),
    ),
    "Email and calendar": (
        ("gmail", "Gmail", "Find email threads, draft replies and send messages."),
        ("outlook", "Microsoft Outlook", "Read and organize messages in your mailbox."),
        ("google_calendar", "Google Calendar", "Find free time and schedule events."),
        ("calendly", "Calendly", "Look up scheduled meetings and invitees."),
        ("cal", "Cal.com", "Find event types and linked calendars."),
    ),
    "Documents and knowledge": (
        ("notion", "Notion", "Find workspace pages and read project notes."),
        ("googledocs", "Google Docs", "Find documents and read their contents."),
        ("googleslides", "Google Slides", "Read presentations and build slide decks."),
        ("confluence", "Confluence", "Find team decisions across pages and spaces."),
        ("share_point", "SharePoint", "Find workspace lists and people."),
        ("notebook_lm", "NotebookLM", "Explore notebooks and their source material."),
        ("google_classroom", "Google Classroom", "Find courses and review assignments."),
    ),
    "CRM and sales": (
        ("hubspot", "HubSpot", "Find contacts, companies and sales deals."),
        ("salesforce", "Salesforce", "Track leads and opportunities in your pipeline."),
        ("attio", "Attio", "Find CRM records, lists and account notes."),
        ("zoho", "Zoho CRM", "Look up leads and account records."),
        ("zoho_bigin", "Zoho Bigin", "Review pipeline records by module."),
        ("dynamics365", "Dynamics 365", "Find lead records and customer invoices."),
        ("capsule_crm", "Capsule CRM", "Find contacts and their outstanding tasks."),
        ("gong", "Gong", "Review sales calls and prospect activity."),
    ),
    "Project management": (
        ("asana", "Asana", "Track project milestones and assigned tasks."),
        ("trello", "Trello", "Review boards, lists and cards."),
        ("jira", "Jira", "Track sprint progress and outstanding issues."),
        ("clickup", "ClickUp", "Look up tasks across workspace lists."),
        ("linear", "Linear", "Find issues and track project progress."),
        ("monday", "monday.com", "Read board items and their status."),
        ("wrike", "Wrike", "Find project folders and assigned work."),
        ("todoist", "Todoist", "Review tasks across your projects."),
        ("googletasks", "Google Tasks", "Find to-dos across task lists."),
        ("ticktick", "TickTick", "Review project tasks and deadlines."),
        ("dart", "Dart", "Read project tasks and their comments."),
    ),
    "Developer tools": (
        ("github", "GitHub", "Review repositories, issues and pull requests."),
        ("gitlab", "GitLab", "Check pipeline runs, release tags and members."),
        ("bitbucket", "Bitbucket", "Review pull requests across workspaces."),
        ("sentry", "Sentry", "Investigate errors and monitor project health."),
        ("supabase", "Supabase", "Check project health and deployed functions."),
        ("pagerduty", "PagerDuty", "Review incidents and on-call schedules."),
        ("prisma", "Prisma", "Inspect databases and their schemas."),
        ("stack_exchange", "Stack Exchange", "Find technical questions and answers."),
        ("crowdin", "Crowdin", "Track localization files and translation progress."),
    ),
    "Marketing and social": (
        ("linkedin", "LinkedIn", "Share updates on your LinkedIn feed."),
        ("mailchimp", "Mailchimp", "Review campaign results and audience reports."),
        ("facebook", "Facebook", "Read page posts and audience comments."),
        ("instagram", "Instagram", "Review post performance and audience insights."),
        ("reddit", "Reddit", "Find discussions across relevant communities."),
        ("pinterest", "Pinterest", "Explore pins and boards."),
        ("youtube", "YouTube", "Review channel statistics and video details."),
        ("googleads", "Google Ads", "Look up campaigns and advertising audiences."),
        ("reddit_ads", "Reddit Ads", "Review ads and the communities they reach."),
        ("pinterest_ads", "Pinterest Ads", "Review campaigns, ad groups and individual ads."),
        ("dub", "Dub", "Track short links and their clicks."),
        ("kit", "Kit", "Find subscriber segments, tags and signup forms."),
        ("omnisend", "Omnisend", "Look up marketing contacts and products."),
        ("typeform", "Typeform", "Review survey questions and responses."),
    ),
    "Finance and payments": (
        ("stripe", "Stripe", "Track customer payments and revenue."),
        ("quickbooks", "QuickBooks", "Look up account balances and customer records."),
        ("moneybird", "Moneybird", "Find sales invoices and billing contacts."),
        ("zoho_invoice", "Zoho Invoice", "Review invoices, payments and expenses."),
        ("freshbooks", "FreshBooks", "Look up client businesses and billing projects."),
    ),
    "Support": (
        ("zendesk", "Zendesk", "Find support tickets and follow their progress."),
        ("intercom", "Intercom", "Review customer conversations and replies."),
        ("gorgias", "Gorgias", "Find customer profiles and support tickets."),
    ),
    "Storage": (
        ("google_drive", "Google Drive", "Find files and folders across your Drive."),
        ("one_drive", "OneDrive", "Find files in your Microsoft cloud storage."),
        ("dropbox", "Dropbox", "Search shared folders and read files."),
        ("box", "Box", "Browse folders and inspect file details."),
        ("googlephotos", "Google Photos", "Find photos and videos in shared albums."),
    ),
    "Analytics": (
        ("google_analytics", "Google Analytics", "Explore analytics accounts and audience segments."),
        ("google_search_console", "Google Search Console", "Inspect indexed URLs, sites and sitemaps."),
    ),
    "Design": (
        ("figma", "Figma", "Inspect design files, components and styles."),
        ("canva", "Canva", "Find designs and reusable brand templates."),
        ("miro", "Miro", "Explore team whiteboards and workspaces."),
        ("mural", "Mural", "Read canvas objects and workshop files."),
    ),
    "E-commerce": (
        ("gumroad", "Gumroad", "Review product sales and subscriptions."),
        ("shippo", "Shippo", "Look up orders, shipping addresses and refunds."),
    ),
    "People and operations": (
        ("greenhouse", "Greenhouse", "Track job openings, interviews and applications."),
        ("harvest", "Harvest", "Review client projects and time entries."),
        ("google_maps", "Google Maps", "Find places and look up address coordinates."),
    ),
    "Spreadsheets and data": (
        ("google_sheets", "Google Sheets", "Read spreadsheet ranges and append rows."),
        ("excel", "Microsoft Excel", "Look up cell ranges in workbooks."),
        ("airtable", "Airtable", "Explore bases, tables and their records."),
        ("googlebigquery", "Google BigQuery", "Query datasets in your data warehouse."),
    ),
}


def logo_url(key: str) -> str:
    return f"https://logos.composio.dev/api/{key}"


def _directory() -> tuple[ToolkitInfo, ...]:
    entries = []
    for category, apps in _DIRECTORY.items():
        for provider, name, description in apps:
            key = ALIASES.get(provider, provider)
            entries.append(ToolkitInfo(key, name, description, category, logo_url(key)))
    return tuple(entries)


CATALOG = _directory()
BY_KEY = {app.key: app for app in CATALOG}
_CATEGORY_NAMES = {name.casefold(): name for name in _DIRECTORY} | {
    "crm": "CRM and sales",
    "sales": "CRM and sales",
    "productivity": "Project management",
}


def canonical_category(category: str) -> str:
    return _CATEGORY_NAMES.get(category.strip().casefold(), "Developer tools")
