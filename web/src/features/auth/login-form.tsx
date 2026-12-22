"use client";

import { ArrowUpRight } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ThemeSwitch } from "@/components/theme/theme-switch";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Notice } from "@/components/ui/notice";
import { AgentLogo } from "@/features/agents/agent-logo";
import { api, isApiError } from "@/lib/api";
import { PRODUCT_NAME } from "@/lib/brand";

import "./login.css";

export function LoginForm({ destination }: { destination: string }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const password = new FormData(event.currentTarget).get("password");
    setPending(true);
    setError(null);
    try {
      await api.post<void>("/auth/login", { password }, { redirect: "error" });
      window.location.replace(destination);
    } catch (err) {
      setError(isApiError(err) ? err.message : "Could not sign in. Try again.");
      setPending(false);
    }
  }

  return (
    <main className="login-frame grid min-h-dvh place-items-center bg-sunken px-4 py-10">
      <section className="glass-panel w-full max-w-[26rem] rounded-2xl p-6 sm:p-8">
        <div className="mb-8 flex items-center gap-3">
          <AgentLogo is_orchestrator size={44} />
          <span className="mr-auto font-brand text-xl">{PRODUCT_NAME}</span>
          <ThemeSwitch compact side="bottom" />
        </div>
        <h1 className="mb-5 font-display text-title">Sign in</h1>
        <form method="post" onSubmit={submit} className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="owner-password">Owner password</Label>
            <Input
              id="owner-password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              maxLength={1024}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? "sign-in-error" : undefined}
              className="h-10"
            />
          </div>
          {error ? (
            <div id="sign-in-error">
              <Notice tone="danger" title={error} live />
            </div>
          ) : null}
          <Button variant="primary" size="lg" type="submit" pending={pending}>
            Sign in
          </Button>
        </form>
        <Link href="/dev/map" prefetch={false}
          className="group mt-7 flex items-center gap-3 rounded-sm border-t border-rule pt-5 text-small font-medium">
          <span aria-hidden="true" className="flex -space-x-1.5">
            <AgentLogo product="claude" size={32} />
            <AgentLogo product="grok_bot" size={32} />
            <AgentLogo product="muse" size={32} />
          </span>
          <span className="group-hover:underline">Explore the interactive demo</span>
          <ArrowUpRight className="ml-auto shrink-0 text-muted-foreground" size={16} aria-hidden="true" />
        </Link>
      </section>
    </main>
  );
}
