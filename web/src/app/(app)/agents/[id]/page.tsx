// Next 16: `params` is a Promise; await it.
import type { Metadata } from "next";

import { AgentPage } from "@/features/agents/agent-page";

export const metadata: Metadata = { title: "Agent" };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <AgentPage id={id} />;
}
