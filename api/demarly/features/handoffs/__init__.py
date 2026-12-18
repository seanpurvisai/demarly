"""Handoffs: one piece of work sent to one agent, from queue to result.

`service` holds the lifecycle (compare-and-set transitions, leases, questions, follow-ups),
`dispatch` sends queued handoffs through an adapter, `tools` is what agents call over MCP, and
`router` is the REST surface. The contract is in docs/build/API-orchestration.md.
"""
