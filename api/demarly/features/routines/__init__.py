"""Routines: saved prompts a Demarly-managed agent runs on a schedule.

`schedule` computes next run times, `service` holds CRUD, run-now and the scheduler tick, `jobs`
registers the recurring tick and the per-run dispatch job, `router` is the REST surface. Every run is
an ordinary handoff, so it appears wherever handoffs and managed runs already do.
"""
