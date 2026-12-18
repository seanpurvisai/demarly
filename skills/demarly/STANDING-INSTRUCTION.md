# Standing instructions for pull-only assistants

Use these with assistants that cannot be woken by Demarly (for example Muse or Claude Duet). Replace `<AGENT NAME>` with the agent name shown in Demarly. Paste the Handoffs procedure from `skills/demarly/SKILL.md` above the prompt, or the short version in `INSTRUCTIONS-short.md`, so the assistant can follow the steps.

## 1. At the start of each session or task

```
Whenever you start a session or finish a task, check the Demarly inbox for handoffs addressed to <AGENT NAME> and work them using the procedure above. Call handoff_inbox with agent set to <AGENT NAME>. For each item of kind "new", call handoff_read, then handoff_accept, do the work, report with handoff_progress, and end with handoff_finish or handoff_fail. For "follow_up" items, call handoff_read and continue. If a stop is requested, stop. Ignore items addressed to other agents.
```

## 2. Scheduled routine that drains the inbox

Create this as a routine in the assistant's scheduler, set to run every 5 minutes (the minimum interval).

```
Every run, check the Demarly inbox for handoffs addressed to <AGENT NAME>. Call handoff_inbox with agent set to <AGENT NAME>. If it returns no items, stop. For each item, work it using the procedure above: "new" items go through handoff_read, handoff_accept, handoff_progress, then handoff_finish or handoff_fail; "follow_up" items mean call handoff_read and continue; a stop request means stop without finishing. Never work items addressed to other agents, and do not repeat any write that is waiting for approval.
```
