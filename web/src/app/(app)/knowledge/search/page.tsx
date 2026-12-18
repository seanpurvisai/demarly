import type { Metadata } from "next";

import { Retrieval } from "@/features/knowledge/retrieval";

export const metadata: Metadata = { title: "Retrieval test" };

export default function RetrievalPage() {
  return (
    <Retrieval />
  );
}
