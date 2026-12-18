-- Route already-issued pairing links through the shared registration slot.
INSERT INTO connect_attempts (tenant_id, link_id, product, phase, phase_timestamps, registered_at, agent_id)
SELECT d.tenant_id, d.link_id, CASE d.harness WHEN 'hermes' THEN 'hermes' ELSE 'custom' END,
       CASE WHEN d.agent_id IS NULL THEN 'waiting' ELSE 'connected' END,
       CASE WHEN d.agent_id IS NULL THEN jsonb_build_object('waiting', l.created_at)
            ELSE jsonb_build_object('waiting', l.created_at, 'connected', now()) END,
       CASE WHEN d.agent_id IS NOT NULL THEN now() END, d.agent_id
FROM vps_devices d JOIN agent_links l ON l.tenant_id = d.tenant_id AND l.id = d.link_id
WHERE l.status IN ('pending', 'active')
ON CONFLICT (link_id) DO NOTHING;
