import type { Metadata } from "next";

import { LoginForm } from "@/features/auth/login-form";
import { loginDestination } from "@/features/auth/redirect";

export const metadata: Metadata = {
  title: "Sign in",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

type SearchParams = Promise<{ next?: string | string[] }>;

export default async function LoginPage({ searchParams }: { searchParams: SearchParams }) {
  const { next } = await searchParams;
  return <LoginForm destination={loginDestination(typeof next === "string" ? next : undefined)} />;
}
