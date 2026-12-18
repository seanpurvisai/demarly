"""Desk: the orchestrator chat. Threads, messages, the thread event stream, and routing of user
messages to handoffs. `routing/` (the real router) is added by the router package; until it exists
`fallback.py` routes by `@mention`. The contract is in docs/build/API-orchestration.md.
"""
