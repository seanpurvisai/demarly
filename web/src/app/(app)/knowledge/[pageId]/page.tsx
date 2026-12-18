import type { Metadata } from "next";

import { PageView } from "@/features/knowledge/page-view";

export const metadata: Metadata = { title: "Page" };

export default async function KnowledgePagePage({ params }: { params: Promise<{ pageId: string }> }) {
  const { pageId } = await params;
  return (
    <PageView pageId={pageId} />
  );
}
