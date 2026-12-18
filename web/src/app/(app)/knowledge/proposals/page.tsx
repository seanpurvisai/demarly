import type { Metadata } from "next";

import { Proposals } from "@/features/knowledge/proposals";

export const metadata: Metadata = { title: "Proposals" };

export default function ProposalsPage() {
  return (
    <Proposals />
  );
}
