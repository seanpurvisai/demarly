import type { Metadata } from "next";

import { ChangeLog } from "@/features/knowledge/change-log";

export const metadata: Metadata = { title: "Change log" };

export default function ChangeLogPage() {
  return <ChangeLog />;
}
