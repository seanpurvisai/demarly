from datetime import timedelta
from uuid import UUID

from demarly import db
from demarly.adapters.runs_http import build_input, parse_usage
from demarly.features.bridge.runs import ACTIVE, TERMINAL_EVENTS, frame, text_value
from demarly.features.handoffs import service
from demarly.features.handoffs.states import ACCEPTED, DONE, EXPIRED, FAILED, STOP_REQUESTED, WORKING
from demarly.safety import wrap_untrusted

from .schemas import LEASE, Event
from .service import Device

_ROWS = """
    SELECT r.*, h.state, h.state_version, h.remote_id, h.lease_expires_at AS handoff_deadline,
           h.answer, h.question_id, r.created_at + interval '24 hours' AS cap_at
    FROM vps_runs r JOIN handoffs h ON h.tenant_id = r.tenant_id AND h.id = r.handoff_id
    JOIN vps_devices d ON d.tenant_id = r.tenant_id AND d.link_id = r.link_id
    WHERE r.tenant_id = $1 AND r.link_id = $2 AND h.link_id = r.link_id AND h.agent_id = d.agent_id
"""


async def poll(device: Device, instance: UUID, agent: UUID) -> list[dict]:
    now = service.utcnow()
    rows = await db.fetch(
        _ROWS + " AND h.state = ANY($3::text[])", device.tenant_id, device.link_id, [*ACTIVE, STOP_REQUESTED]
    )
    commands = []
    for row in rows:
        run_id = str(row["handoff_id"])
        if not live(row, now):
            if row["instance_id"] == instance:
                commands.append(frame("discard", run_id=run_id))
            continue
        job = row["job"]
        if row["instance_id"] != instance:
            # The router holds the device lock and has fenced the previous socket. Persist the
            # resume instruction before sending it so it survives a disconnect before delivery.
            job = {**job, "type": "resume"}
            await db.execute(
                """
                UPDATE vps_runs SET instance_id = $4, job = $5
                WHERE tenant_id = $1 AND link_id = $2 AND handoff_id = $3
                """,
                device.tenant_id,
                device.link_id,
                row["handoff_id"],
                instance,
                job,
            )
        if job["type"] == "resume":
            identity = (
                {key: row["control"][key] for key in ("gate", "request_id", "generation")}
                if row["control"]
                else {}
            )
            commands.append(
                frame(
                    "resume",
                    run_id=run_id,
                    idempotency_key=job["idempotency_key"],
                    seq=row["last_seq"],
                    remote_id=row["remote_id"] or "",
                    hermes_seq=job.get("hermes_seq"),
                    **identity,
                )
            )
        if row["state"] == STOP_REQUESTED:
            commands.append(frame("stop", run_id=run_id))
        elif not row["last_seq"] and job["type"] == "job":
            commands.append(job)
        elif command := control_command(row):
            commands.append(command)
    if any(live(row, now) for row in rows):
        return commands
    row = await db.fetchrow(
        """
        SELECT h.* FROM handoffs h JOIN agents a ON a.tenant_id = h.tenant_id AND a.id = h.agent_id
        WHERE h.tenant_id = $1 AND h.link_id = $2 AND h.agent_id = $3
          AND a.link_id = $2 AND a.adapter_type = 'bridge' AND a.paused_at IS NULL AND a.status <> 'paused'
          AND h.state = 'sent' AND h.lease_expires_at > now()
          AND NOT EXISTS (SELECT 1 FROM vps_runs r WHERE r.tenant_id = h.tenant_id AND r.handoff_id = h.id)
        ORDER BY h.created_at LIMIT 1 FOR UPDATE OF h SKIP LOCKED
        """,
        device.tenant_id,
        device.link_id,
        agent,
    )
    if row:
        job = frame(
            "job",
            run_id=str(row["id"]),
            idempotency_key=f"demarly:{row['public_id']}:{row['dispatch_attempts']}",
            job={"input": build_input(row)},
        )
        await service.transition(
            device.tenant_id,
            row["id"],
            ACCEPTED,
            expected_version=row["state_version"],
            reason="Reserved for the connected VPS.",
            now=now,
        )
        await db.execute(
            """
            INSERT INTO vps_runs (tenant_id, link_id, handoff_id, instance_id, job, lease_expires_at)
            VALUES ($1, $2, $3, $4, $5, $6)
            """,
            device.tenant_id,
            device.link_id,
            row["id"],
            instance,
            job,
            now + timedelta(seconds=LEASE),
        )
        commands.append(job)
    return commands


def live(row: dict, now) -> bool:
    return min(row["lease_expires_at"], row["handoff_deadline"]) > now


def control_command(row: dict) -> dict | None:
    control = row["control"]
    if not control or not row["answer"] or control["question_id"] != row["question_id"]:
        return None
    payload = {key: control[key] for key in ("gate", "request_id", "generation")}
    if control["gate"] == "approval":
        payload["choice"] = "once" if row["answer"].strip().lower() in ("yes", "once") else "deny"
    else:
        payload["answer"] = wrap_untrusted(row["answer"], "clarification_answer", 20_000)
    return frame("control", run_id=str(row["handoff_id"]), **payload)


async def heartbeat(device: Device, instance: UUID, active: list[UUID]) -> list[dict]:
    messages = [frame("heartbeat")]
    for run_id in active:
        row = await db.fetchrow(
            _ROWS + " AND r.instance_id = $3 AND r.handoff_id = $4 FOR UPDATE OF h",
            device.tenant_id,
            device.link_id,
            instance,
            run_id,
        )
        now = service.utcnow()
        if not row or row["state"] not in (*ACTIVE, STOP_REQUESTED) or not live(row, now):
            messages.append(frame("discard", run_id=str(run_id)))
            continue
        await renew(device.tenant_id, row, now)
        if row["state"] in ACTIVE:
            await db.execute(
                """
                UPDATE handoffs SET lease_expires_at = least(now() + interval '2 hours', lease_cap_at)
                WHERE tenant_id = $1 AND id = $2
                """,
                device.tenant_id,
                run_id,
            )
    return messages


async def renew(tenant_id: UUID, row: dict, now) -> None:
    await db.execute(
        "UPDATE vps_runs SET lease_expires_at = $3 WHERE tenant_id = $1 AND handoff_id = $2",
        tenant_id,
        row["handoff_id"],
        min(now + timedelta(seconds=LEASE), row["cap_at"]),
    )


async def event(device: Device, instance: UUID, incoming: Event) -> dict:
    tenant_id, run_id = device.tenant_id, incoming.run_id
    row = await db.fetchrow(
        _ROWS + " AND r.instance_id = $3 AND r.handoff_id = $4 FOR UPDATE OF h",
        tenant_id,
        device.link_id,
        instance,
        run_id,
    )
    discard = frame("discard", run_id=str(run_id))
    if not row:
        return discard
    if incoming.seq <= row["last_seq"]:
        return frame("ack", run_id=str(run_id), seq=row["last_seq"])
    if incoming.seq != row["last_seq"] + 1:
        raise ValueError("VPS event sequence gap.")
    now = service.utcnow()
    if row["state"] not in (*ACTIVE, STOP_REQUESTED) or not live(row, now):
        return discard
    await apply_event(tenant_id, row, incoming)
    job = row["job"]
    cursor = incoming.data.get("hermes_seq")
    if type(cursor) is int and -1 <= cursor < 2**53 and cursor >= job.get("hermes_seq", -1):
        job = {**job, "hermes_seq": cursor}
    await db.execute(
        "UPDATE vps_runs SET last_seq = $3, job = $4 WHERE tenant_id = $1 AND handoff_id = $2",
        tenant_id,
        run_id,
        incoming.seq,
        job,
    )
    if incoming.event == "run.completed" and incoming.data.get("settled") is True and row["state"] == WORKING:
        await db.execute(
            """
            UPDATE connect_attempts SET test_receipt_at = clock_timestamp()
            WHERE tenant_id = $1 AND link_id = $2 AND test_handoff_id = $3
              AND proof_kind = 'vps_hermes' AND phase = 'testing_wake' AND delivery_check_expires_at > now()
            """,
            tenant_id, device.link_id, run_id,
        )
    await renew(tenant_id, row, now)
    return frame("ack", run_id=str(run_id), seq=incoming.seq)


async def apply_event(tenant_id: UUID, row: dict, incoming: Event) -> None:
    run_id, kind, data = incoming.run_id, incoming.event, incoming.data
    if row["state"] == STOP_REQUESTED:
        if kind in TERMINAL_EVENTS and data.get("settled") is True:
            await service.acknowledge_stop(tenant_id, run_id)
        return
    if kind == "run.started":
        if row["state"] == ACCEPTED:
            await service.transition(
                tenant_id,
                run_id,
                WORKING,
                expected_version=row["state_version"],
                fields={"remote_id": text_value(data.get("remote_id"), 200)},
            )
        return
    if kind in ("gate.requested", "gate.settled"):
        await apply_gate(tenant_id, run_id, kind, data, row)
        return
    if kind in TERMINAL_EVENTS:
        if usage := parse_usage(data):
            await service.record_usage(tenant_id, run_id, usage)
        if kind == "run.completed":
            await service.finalize(
                tenant_id,
                run_id,
                DONE,
                result={
                    "summary": text_value(data.get("output")),
                    "citations": [],
                },
            )
        else:
            error = text_value(data.get("error")) or "Hermes ended before completing the handoff."
            await service.finalize(tenant_id, run_id, FAILED, error=error)
        return
    if kind == "message.delta":
        transcript, payload = "assistant", {"text": text_value(data.get("delta"))}
    elif kind == "tool.started":
        transcript, payload = (
            "tool_call",
            {
                "name": text_value(data.get("tool_name"), 200),
                "tool_use_id": text_value(data.get("tool_call_id"), 200),
            },
        )
    else:
        transcript, payload = (
            "tool_result",
            {
                "tool_use_id": text_value(data.get("tool_call_id"), 200),
                "content": text_value(data.get("result")),
                "is_error": kind == "tool.failed",
            },
        )
    await service.append_event(tenant_id, run_id, transcript, payload, renew_lease=True)


async def apply_gate(tenant_id: UUID, run_id: UUID, kind: str, data: dict, row: dict) -> None:
    gate = data.get("gate")
    request_id = text_value(data.get("request_id"), 256)
    generation = data.get("generation")
    if gate not in ("clarify", "approval") or not request_id or type(generation) is not int or generation < 0:
        raise ValueError("Invalid Hermes control identity.")
    identity = {"gate": gate, "request_id": request_id, "generation": generation}
    current = row["control"]
    matches = current and all(current[key] == value for key, value in identity.items())
    if kind == "gate.settled":
        if not matches:
            return
        if row["state"] != WORKING:
            await service.transition(
                tenant_id,
                run_id,
                WORKING,
                expected_version=row["state_version"],
                reason="The Hermes request was resolved locally.",
            )
        control = None
    else:
        if matches:
            return
        question = text_value(data.get("question")).strip()
        if not question:
            raise ValueError("The Hermes control has no question.")
        if gate == "approval":
            question = f"Hermes approval: {question}\nReply yes to approve once or no to deny."
        asked = await service.ask(tenant_id, run_id, question, keep_lease=True)
        control = {**identity, "question_id": asked["question_id"]}
    await db.execute(
        "UPDATE vps_runs SET control = $3 WHERE tenant_id = $1 AND handoff_id = $2",
        tenant_id,
        run_id,
        control,
    )


async def expire(device: Device, run_id: UUID) -> None:
    row = await db.fetchrow(
        _ROWS + " AND r.handoff_id = $3 FOR UPDATE OF h",
        device.tenant_id,
        device.link_id,
        run_id,
    )
    if row and row["state"] in ACTIVE and row["lease_expires_at"] <= service.utcnow():
        await service.finalize(device.tenant_id, run_id, EXPIRED, error="The VPS work lease expired.")
