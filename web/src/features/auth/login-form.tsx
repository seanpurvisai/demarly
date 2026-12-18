"use client";

import { useState, type FormEvent } from "react";

import { BrandMark } from "@/components/shell/brand";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Notice } from "@/components/ui/notice";
import { api, isApiError } from "@/lib/api";
import { PRODUCT_NAME } from "@/lib/brand";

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
    <main className="grid min-h-dvh place-items-center bg-background px-4 py-10">
      <section className="w-full max-w-sm rounded-xl border border-rule bg-surface p-6 shadow-sm sm:p-8">
        <div className="mb-7 flex items-center gap-2.5">
          <BrandMark size={28} />
          <span className="font-display text-section text-foreground">{PRODUCT_NAME}</span>
        </div>
        <h1 className="mb-5 text-section font-semibold text-foreground">Sign in</h1>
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
      </section>
    </main>
  );
}
