"use client";

import { LogOut } from "lucide-react";
import { useState } from "react";

import { Tooltip } from "@/components/ui/tooltip";
import { useToast } from "@/components/ui/toast";
import { api } from "@/lib/api";
import { useMe } from "@/lib/me";
import { cn } from "@/lib/utils";

import { goToLogin } from "./redirect";

export function SignOut({ collapsed }: { collapsed: boolean }) {
  const { me, error } = useMe();
  const { toast } = useToast();
  const [pending, setPending] = useState(false);
  if (me?.authMode !== "password" || error) return null;

  async function signOut() {
    setPending(true);
    try {
      await api.post<void>("/auth/logout");
      goToLogin();
    } catch (err) {
      toast({ title: "Could not sign out", description: err instanceof Error ? err.message : undefined, tone: "danger" });
      setPending(false);
    }
  }

  const button = (
    <button
      type="button"
      onClick={signOut}
      disabled={pending}
      aria-busy={pending || undefined}
      aria-label={collapsed ? "Sign out" : undefined}
      className={cn(
        "flex h-8 w-full items-center gap-2.5 rounded-md text-small font-medium text-muted-foreground",
        "hover:bg-hover hover:text-foreground disabled:opacity-50 pointer-coarse:h-11",
        collapsed ? "mx-auto w-9 justify-center" : "px-2.5",
      )}
    >
      <LogOut className="size-4 shrink-0" aria-hidden="true" />
      {collapsed ? null : "Sign out"}
    </button>
  );
  return <li>{collapsed ? <Tooltip content="Sign out" side="right">{button}</Tooltip> : button}</li>;
}
