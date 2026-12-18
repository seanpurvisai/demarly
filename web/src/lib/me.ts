"use client";
// The signed-in user and workspace, from GET /api/me. Used by the shell; features may use it.
//
// The response shape is not fixed by SPEC yet. This reads the likely shapes defensively:
//   { user: {id, email, name}, tenant: {id, name, slug} }        (tables in SPEC §4)
//   { user: {...}, workspace: {id, name, slug} }                 (UI word "workspace")
//   { id, email, name, tenant_id, tenant_name }                  (flat)
import { useApi } from "@/lib/swr";

export type Workspace = { id: string; name: string; slug?: string };
export type MeUser = { id: string; email: string; name?: string | null };
export type MeFeatures = Record<string, unknown>;
export type Me = { user: MeUser; workspace: Workspace | null; features: MeFeatures; authMode: string | null };

type Raw = Record<string, unknown>;

function asObj(v: unknown): Raw | null {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Raw) : null;
}
function str(v: unknown): string | undefined {
  return typeof v === "string" && v ? v : undefined;
}

export function normaliseMe(raw: unknown): Me | null {
  const r = asObj(raw);
  if (!r) return null;
  const u = asObj(r.user) ?? r;
  const w = asObj(r.workspace) ?? asObj(r.tenant);
  const user: MeUser = { id: str(u.id) ?? "", email: str(u.email) ?? "", name: str(u.name) ?? null };
  let workspace: Workspace | null = null;
  if (w && str(w.name)) workspace = { id: str(w.id) ?? "", name: str(w.name)!, slug: str(w.slug) };
  else if (str(r.tenant_name)) workspace = { id: str(r.tenant_id) ?? "", name: str(r.tenant_name)! };
  return { user, workspace, features: asObj(r.features) ?? {}, authMode: str(r.auth_mode) ?? null };
}

export function useMe() {
  const res = useApi<unknown>("/me", { revalidateOnFocus: false });
  return { ...res, me: res.data === undefined ? undefined : normaliseMe(res.data) };
}
