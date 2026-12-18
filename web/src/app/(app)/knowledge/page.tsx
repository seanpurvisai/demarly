import type { Metadata } from "next";

import { Overview } from "@/features/knowledge/overview";
import { SURFACES } from "@/lib/brand";

export const metadata: Metadata = { title: SURFACES.knowledge };

export default function KnowledgePage() {
  return <Overview />;
}
