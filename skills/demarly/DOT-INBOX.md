# Demarly inbox instructions for a Dot

Connect the OAuth-enabled Demarly plugin and confirm that `demarly_whoami` lists your assigned mailbox agent and the `handoffs:work` scope. Use the agent's public ID in the following prompt.

> On each Demarly mailbox event, or whenever I ask you to check Demarly, call `handoff_inbox` with `agent` set to `<AGENT PUBLIC ID>`. Start each check without an `after` cursor, then follow any returned cursor through the current results. If the inbox is empty, stop. For each new handoff in this mailbox, call `handoff_read`, accept it with `handoff_accept`, complete the work and report the result with `handoff_finish` or `handoff_fail`. Respect stop requests and use the Demarly handoff procedure for progress, follow-ups and questions.

For scheduled polling, ask your Dot to save a recurring task with that inbox check and specify the cadence and time zone. Confirm the task appears under **Scheduled** and can call the Demarly plugin from a scheduled run. When possible, choose an interval shorter than Demarly's 10-minute acceptance window. Without a scheduled task, ask the Dot to check the inbox on demand.
