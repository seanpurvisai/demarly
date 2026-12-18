import type { Metadata } from "next";

import { HandoffView } from "@/features/handoffs";
import { SURFACES } from "@/lib/brand";

export const metadata: Metadata = { title: SURFACES.handoff };

export default async function HandoffPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <HandoffView id={id} />;
}
