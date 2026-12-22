import { BrowsePages } from "@/features/knowledge/browse-pages";
import { ChangeLog } from "@/features/knowledge/change-log";
import { PageView } from "@/features/knowledge/page-view";
import { Proposals } from "@/features/knowledge/proposals";
import { Retrieval } from "@/features/knowledge/retrieval";

export default async function DemoNote({ params }: { params: Promise<{ pageId: string }> }) {
  const { pageId } = await params;
  switch (pageId) {
    case "browse": return <BrowsePages />;
    case "log": return <ChangeLog />;
    case "proposals": return <Proposals />;
    case "search": return <Retrieval />;
    default: return <PageView pageId={pageId} />;
  }
}
