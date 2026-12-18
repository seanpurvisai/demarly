import type { Metadata } from "next";

import { AgentsView } from "@/features/agents/agents-view";
import { SURFACES } from "@/lib/brand";

export const metadata: Metadata = { title: SURFACES.agents };

export default function AgentsPage() {
  return <AgentsView />;
}
