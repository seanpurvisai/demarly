import type { ReactNode } from "react";

import { KnowledgeShell } from "@/features/knowledge/shell";

export default function KnowledgeDemo({ children }: { children: ReactNode }) {
  return <KnowledgeShell>{children}</KnowledgeShell>;
}
